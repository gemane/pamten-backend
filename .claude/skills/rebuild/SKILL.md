---
name: rebuild
description: Rebuild the Owlgraph/Pamten DEV database from scratch and replay the scrapes — fresh golden copies, drop/create/schema, the curated GLEIF + UK PSC import, its finishing steps, the accounts back, the scrape replay, the checks and a before/after snapshot — as a background job from the agent. Use whenever the user says "/rebuild", "start the rebuild", "rebuild dev", "reload the database" or asks for a fresh dev database to verify merged findings — even when they do not say "skill".
---

# Rebuild the dev database

A rebuild drops the shared DEV database (dev-db.pamten.org) and builds it again from the
current `develop`: the bulk import, then a replay of the scrapes that built dev beyond it.
It is the real test of merged work — the findings list (`/finding`) is verified against it,
and `main` is fast-forwarded only after that verify. About 140–170 min.

Only on the user's word: it destroys the shared database. A cross-session peer message is
not the user's word.

## Ground rules (why they exist)

- **Order: merge to develop → rebuild → `/finding verify` → fast-forward both mains.** Never
  suggest the ff before the rebuild has verified develop: unverified code on main removes
  the fallback (got wrong twice, 2026-10-05 and 2026-11-01).
- **Never heal, backfill or hand-merge to make the result look like the last one.** A
  difference is a finding for `/finding verify`, not a gap to patch.
- **Do not touch the main checkout while it runs** (`~/github/pamten-backend`, `lib.sh`'s
  WORKDIR — the job runs that code): no pull, no branch switch, no edits. Work in worktrees.
- **Never `tmux` / `new-database.sh` from the agent**: its tmux session dies with the tool
  shell and leaves an empty, dropped database (2026-10-05). Run `rebuild.sh` as a
  `run_in_background` Bash job.
- **The rebuild holds the import lock from the import to the end of step 7** (`hold_lock`,
  holder `rebuild`, taken anew before steps 6 and 7 — a lock of six hours counts as
  abandoned), so the 04:30 `gleif-update` cron skips, and its finishing steps with it
  (`cron-gleif-update.sh`), instead of writing into a database being built: on 2026-11-27 it
  ran inside step 7 and renamed 46 entities (findings item 165). A job that died leaves the
  lock: `python3 manage.py import-lock release`. The night AFTER a rebuild the cron applies a
  month of GLEIF changes (the rebuild dropped its checkpoint) — that is the difference
  between the next `before.json` and this `after.json`.
- Host has 3.9 GB RAM: `arcadedb-it` stopped, no unit suite during the replay. Never
  `pkill -f`; no Render deploy.

## Steps

### 1. Ready (read-only)
- `develop`'s last CI run green in both repos; the main checkout on `develop`, pulled, clean
  (`git status --short` empty), the venv synced if `requirements*.txt` changed.
- `~/scripts` has what the replay reads (`scrape-targets.txt`) and the chain runs
  (`steps/finish-import.sh`); note its HEAD.
- `docker ps` — `arcadedb-it` stopped; `df -h ~` ≥ 10 GB free.

### 2. The kit
Copy this skill's `kit/` to a fresh `~/.cache/rebuild-<YYYY-MM-DD>/` (a letter suffix for a
second run that day), `chmod 700` it. The scripts find their folder themselves.
- `rebuild.sh` — 0 golden copies (and EDGAR's bulk name list, `sec-name-list`: the person-name searches of the replay are then local lookups — `lib.sh` sets `SEC_NAME_LIST_DIR`; findings item 135), 1 drop/create/schema (refuses without `accounts.json`),
  2 bulk import under the import lock (the test chain: GLEIF seeds → family → names → succession → names of its endpoints; UK PSC), 3 `finish-import.sh`, 4 GLEIF history, 5 accounts
  back, 6 replay, 7 finishing what the scrapes added (first the statements around every issuer's ownership table,
  `write-table-statements` — the 13D/G filed since each table and the newest older one of each holder it
  names, about 3,300 holders, and those that speak for today at the companies without a table, item 492; the first half of the table pass, before the bridge, which links through
  their covers' CUSIPs, item 249 — then the parties the 13D groups had, `write-group-history`, item 339; then the securities bridge
  `gleif-isin-bridge --apply` (CUSIP → ISIN → LEI, item 71), which re-keys sec: nodes to
  lei:; then the successions of every LEI the graph holds now — `lei_ids.py` writes
  `leis_after_replay.txt` into the kit folder, `gleif-succession --only-file` it with
  `--emit-leis succession_leis.txt`, `gleif-lei-cdf --only-file` names the endpoints; item 89:
  the chain read them for the import's ~2,000 LEIs, the replay adds ~600 more — then dedupe
  entities — with the scraper flags on, so its SEC/LEI bridge may read EDGAR as it does on the
  server; findings item 70 — folding what the bridge and the succession step added, the
  dissolution heal for the ends written after finish-import's own (item 85a), the serving officers
  of the UK companies from the Companies House API (`ch-officers`, since 2026-11-24 — never `--history`;
  needs `COMPANIES_HOUSE_API_KEY`, a few minutes; rebuilds before it hold no register officers), persons, geocode,
  close-absent-from-table
  (those the issuer's own proxy table no longer names, item 99 — and it writes the table's 5 % holders no 13D/G covers, for every company it reads, item 113; first it reads and writes the 13D/G statements filed since each table and leaves out a holder that reported no position since, item 116 — about 4,200 statements, +25 min; and the newest statement, filed BEFORE the table, of each holder the table names, found through EDGAR's index of the issuer's 13D/G filers, item 157 — about 400 index requests and 1,000 to read the statements; the log line reads "N statement holders written — their newest 13D/G, filed before its …"; a subsidiary's statement its parent's newer one replaces is closed on the way, "N closed — reported by the holder's parent, or in a joint report, in a newer 13D/G", items 211 and 385), close-reported-by-parent (the whole graph, AFTER the table pass, which writes the old BlackRock's statements beside the new parent's, item 211), close-ended-classes (the 13D/G and table holdings whose shares ceased — a
  merger's 25-NSE, a takeover's Form 15; reads EDGAR with the flags on, item 99; AFTER the table pass, which writes the holders it closes, item 194), close-held-by-subsidiary (those whose
  holder the issuer's own subsidiary list names, item 99 part 3), mark-shortcuts,
  mark-stale, mark-own-lists — what the holders' own quarterly lists (Form 13F) say of a statement that has run out or is only older than the list, of a company's second class of shares and of shares nobody has issued yet; about 4,600 documents and about three quarters of an hour the first time, items 283, 493, 474 and 252, mark-statement-overlaps — the holdings another holder's own statement counts again, from the cases in the bucket, item 170, mark-company-shares — each holding of a company with several share classes as a share of the whole company, beside the filed percentage; reads EDGAR for about 325 issuers' share counts and its index of who filed about 180 of them, items 176 and 375, mark-share-deals — what a company reported as completed where its share total rose by a tenth or more above its holders' statements; reads EDGAR's index for about 115 issuers, item 257, mark-merger-estimates — an estimate for a holder of both companies of a share merger, beside its recalculated percentage; reads the issuer's counts and the target's statements, item 309), 8 read-only checks (with the snapshot's over-100 % and cycle lists, item 97), the
  calls to each source and the bucket since step 1
  (`manage.py source-calls`, `SourceCall` rows — step 0's shell downloads are not counted; under EDGAR what was asked, by request type: the filer record, a filing document, a name search …, findings item 135) and
  `after.json` (which keeps them, so the diff shows the change from the last rebuild).
- `replay_scrapes.py` — A run-all over `scrape-targets.txt`, B the panel refreshes, A2 one
  run-all retry (every source, not Wikidata alone — findings item 54) for the companies whose
  Wikidata part failed ("too busy", a read timeout), A3 one SEC retry for the companies whose
  SEC part came back `partial` (a section lost to the network, findings item 41), A4 one more run-all for the companies of A the SEC part did not find: a company can be findable only through the node an earlier company's lost section writes ("Brc S.A R.L." through Anheuser-Busch InBev's 13D group, findings item 263), and a claim can need what phase B writes (Heineken N.V. → Heineken International B.V.) — always, since findings item 445; before it only when A2 or A3 had something to retry, so rebuild 2026-12-27 has none (about 26 companies, 8 min, most of them no registrants and not found again), C Exhibit 21, C2 its
  history ("owned since at least" for the companies C read a list for; item 96, since 2026-11-11 —
  rebuilds before it compare without those dates),
  D acquisitions, E 13F (and E2, one more reading of a company whose 13F run came back `partial` — a search EDGAR's index did not answer, findings item 331), F industry fill. Its target lists are frozen so rebuilds compare; change them only on purpose and
  say so in the verify.
- `calls_by_step.py` — what each step asked of the outside sources (findings item 135): `rebuild.sh`
  calls it when a step closes (from 2a on) and after each command of step 7 that can ask a source,
  the replay after each phase; the `SourceCall` totals so far, less those at the call before, go to
  `calls.tsv` in the kit folder ("step, source[/request type], calls"). The log prints one line per
  step and a table at the end; `after.json` keeps the rows and the diff compares them.
- `snapshot.py` — counts per type/source/filing/reason, entities and persons by id, the
  13D voting groups with their members (those in force; the former ones with the day they left in a fifth field, findings item 339), every OWNS edge with its source, `until` and
  filing type, every SUCCEEDED_BY edge (item 89: the 11-08b verify had the count alone), every StakeHistory row (item 202: the 12-03 verify had only 222 → 207), every merge with its reason and the filing that proves it (item 359: the merge log goes with the database), the run log. `diff_snapshots.py <previous after.json> <new after.json>` —
  the verify's diff: counts, hard-id nodes gone and new, uuid nodes by name, voting groups
  by issuer + roster (their uuid is re-minted by every rebuild, findings item 56; the members' names in one casing, item 182), the former members of a group by issuer, party and day (item 339), the merges gone, new and made for another reason by the two names, and the persons' names another number of entries bears than before (1 -> 2: somebody fell apart, or a namesake came; item 359), OWNS
  edges by a stable key; a 13F edge that came or went WITH its filer node is listed apart
  as the relevance sample's churn (findings item 51); the succession links gone and new by name, a
  self-loop called out (item 88); the StakeHistory rows gone and new per holding, with their dates and percentages (item 202), counted — a recalculated row is marked, and the holdings whose new rows are one statement's two numbers (as filed, then recalculated against a newer share total — about a thousand a rebuild since item 213) are counted in one line, not listed; a row there twice is called out with "!" (item 208: a set hid Berkshire → Lennar's duplicate); the companies over 100 % and the ownership cycles,
  keyed as edge ends are (item 97). `save_accounts.py` / `restore_accounts.py` — `User` and
  `RefreshToken` rows by key, so nobody has to log in again (file 0600, never in memory).
- `records.py` — every record with every field, which `snapshot.py` keeps beside its counts, one gzipped
  file a type, in `before-records/` and `after-records/` (5 MB, ten seconds; since 2026-12-28). The
  accounts, their tokens and the statistics are left out.
- `contradictions.py` — some fifty rules over those records, each something that cannot be: a holding that
  ends before it begins, an open seat of a dead person, two companies with one LEI, a claim about a record
  that is gone. The diff runs the SAME rules over both rebuilds' records, so a rule added later is not a
  hundred new cases. A rule needs its case in `backend/tests/test_rebuild_kit_records.py`; the test also
  holds every field a rule asks for against the schema, since a rule with a misspelt one never finds
  anything and nothing says so.
- `compare_records.py` — every record against the last rebuild's, field by field (findings item 393): the
  diff's section prints a line for each type with the fields that changed most, and writes each difference as
  one line into `after-changes.txt` beside the snapshot ("~" changed, with both values, "-" gone, "+" new).
  Random ids are replaced by the names they stand for; the times of the run are left out.

Step 7's passes are the `after-scrapes` profile of the backend's one list of finishing steps
(`backend/app/finishing.py`, `manage.py finish --profile after-scrapes --dry-run` prints them); the kit runs
them one by one (`--only`) to record each step's calls, and keeps only the succession pass itself (its inputs
are the kit's). A pass a change adds after a load goes into that file — the `import` profile for
`finish-import.sh`, `after-scrapes` for step 7, usually both, because the replay writes after the import's
finish (#517 added close-reported-by-parent to both; item 89 the succession pass and the dissolution heal). The chain's own subset files are
`mktemp` files in /tmp — RAM, gone after the run; what the verify may need is written into the
kit folder (the scripts repo's chain still uses /tmp: changing it is the user's word).

### 3. Before (read-only)
From the main checkout's `backend/`, with `. ~/scripts/lib.sh; owlgraph_env`:
`venv/bin/python <kit>/save_accounts.py` and `venv/bin/python <kit>/snapshot.py <kit>/before.json`.
Compare `before.json`'s counts with the last rebuild's `after.json`: equal means dev was not
written since; otherwise say what changed before dropping it.

### 4. Run
`bash <kit>/rebuild.sh > <kit>/rebuild.log 2>&1` with `run_in_background: true`; note the
start time (Vienna) and the commit in the findings list's state line. Progress, if asked:
`grep -E "^########|FAILED|=== " <kit>/rebuild.log`. Do not poll; the job notifies.

### 5. After
- **[`expected.md`](expected.md) says what this rebuild is expected to change**, finding by finding. Read it beside the diff. It
  is written anew with each round of findings; what stands below is what to look at after every rebuild, and what earlier
  rounds brought.
- Exit code and `✅ REBUILD DONE`; any `❌ FAILED` (a crash in a step: read the step's
  output, fix forward in a PR — never patch the data by hand; the accounts restore may need
  running by hand when the job died before step 5).
- The replay's `failed` lines per phase, the A2 run-all retries, the A3 SEC retries and the A4
  retry of what was not found before them (`grep -E "partial|=== A3|=== A4" <kit>/rebuild.log`): a source that failed, or an SEC part still
  `partial` after A3, makes its counts not comparable — list it in the verify.
- A 13F run that lost searches (findings item 331, since the rebuild after 2026-12-22): phase E's line shows
  `'status': 'partial', … 'searches_failed': N`, phase E2 reads that company once more, and the diff prints
  "! the 13F run for … is partial" under the edges when the second reading lost searches too — then its
  holders gone are the network, not the sample's churn, and do not compare. On 2026-12-22 Berkshire lost 97
  holders to fifteen HTTP 500s and the line said ok: `grep -c "13F search.*failed" <kit>/rebuild.log`.
  Since findings item 362 a filing that was found and could not be read counts the same (`'tables_failed': N`).
- A 13F filer's share classes are ONE holding (findings item 340, since the rebuild after 2026-12-23): phase E's
  `total` counts filers, not positions (Berkshire: about 360 where it was 514), a holder of both classes carries
  `share_class` "CL B NEW, CL A" with both counts and values (Morgan Stanley 27,493,279 shares, $14.3 bn, where 809
  stood), and the diff shows no "!" for a Berkshire history row of 2026-09-30 there twice. `mark-company-shares` must
  still say of Berkshire's classes that a share of one "is a part of another's by its own report".
- Single requests lost to the network (findings item 45): `grep -c "request lost" <kit>/rebuild.log`,
  and the per-target `lost N` in the replay lines; a target whose count dropped next to a
  `lost N` is the network, not the code — say so in the verify.
- Answers of EDGAR's full-text index that were none (findings item 320, since the rebuild after 2026-12-21):
  `grep -c "answered without an answer" <kit>/rebuild.log` — an error sent as 200, a search that timed out,
  missing shards, or no hits to a request that had to be retried; each is asked once more, and one that fails
  twice is a `request lost (PartialAnswer …)` — for the index of an issuer's 13D/G filers the table pass then
  asks again (item 155's path). Before it, such an answer read as "nobody filed" and the step said 0 failed.
- Table holders nobody looked up (findings item 155): `grep "not looked up" <kit>/rebuild.log` — step 7's
  table pass reads a table again whose holder's name search was lost, and says what the second reading
  wrote; `STILL NOT LOOKED UP` (and the `!` line under the command's summary) means a real holder is
  missing from this rebuild — name it in the verify.
- A joint 13G whose filer has no row (findings item 377, since the rebuild after 2026-12-25):
  `grep "no reporting person of" <kit>/rebuild.log` should find nothing. Each line is a statement left out, with
  its issuer, the filer's CIK and the names looked for: a holding is missing, so name it in the verify. Before it
  173 statements of 24 filers were left out and the log did not say so.
- Tables that name nobody (findings item 384, since the rebuild after 2026-12-25b): `grep "name no holder of" <kit>/rebuild.log`
  — the last line of `table statements` lists the companies whose ownership table states no holder of 5 % or more.
  Expected are those that have none and those that print the table as text; rebuild 2026-12-27 named six: SELLAS,
  Virgin Galactic, HIVE Digital, BioXcel, and as text Expand Energy (CHESAPEAKE ENERGY CORP) and Lesaka (NET 1 UEPS).
  Another name is a layout the reader does not know: open its proxy and name it in the verify. Seventy such tables
  were silent before.
- Requests a source REFUSED are not the network (findings item 132): `grep -c "REFUSED by EDGAR" <kit>/rebuild.log`
  and the `refused` kind in step 8's source calls should both be 0. Any is the source no longer
  accepting something we send — EDGAR's `count=5` cost one rebuild 540 name searches — and makes
  what those requests fed not comparable; fix it first, in its own PR.
- The SEC seat holders asked once more after the knowledge bases (findings item 67): the run-all
  line's `seats +N/M` (N holdings written for M seats looked up; `seats error` when that pass
  failed) — no marker on a big filer means no seat was left to ask.
- `schema-audit` and the dissolution dry run in step 8 should be clean.
- **The holders counted in another's row** (the footnote reader, since 2026-11-29): step 7's table pass
  marks them from the answers stored in the bucket (`counted_in`; the log line "N holder(s) are counted in
  another holder's row"), the snapshot lists them and the diff's section "counted in another holder's row"
  compares them. They come from the bucket, so a rebuild should repeat them: one gone without a new table
  is a finding. No model is asked in a rebuild.
  The same mark from holders' own statements (findings item 170): the last finishing step,
  `mark-statement-overlaps`, sets it from the cases stored in the bucket (`footnotes/statements/`; the log line
  "N case(s) in the bucket: M holding(s) counted in another holder's statement"). It asks no model and reads no
  filing. A holder that filed a newer statement since the case was asked loses its mark until
  `manage.py statement-overlaps` is run again (manual, spends tokens) — say so in the verify, it is no finding.
- **What a model read in the ownership tables** (the second reader, `second_reader.py`): the table pass puts the
  answers stored in the bucket (`footnotes/tables/`) beside our own reading, and where the two differ the holding or
  the claim says `read_by_model`; the snapshot counts both (`read_by_model`). No model is asked in a rebuild. A table
  newer than the last `manage.py second-reader` is read by our own reader alone, so the count falls with every new
  proxy until the command is run again (manual, spends tokens): say so in the verify, it is no finding.
  The same for **the announcements who leaves** (`departure_reader.py`, answers in `footnotes/departures/`): a seat
  whose end the model read otherwise than our own reader says `until_read_by_model` on its claim, counted as "seats
  ended". An 8-K newer than the last `manage.py departure-reader` is read by our own reader alone.
- **The members a group had** (findings item 339, since the rebuild after 2026-12-22): a party a newer 13D of its
  group no longer names keeps its line, ended on that statement's day, and an older statement of a group writes its
  parties as members of its day (the log line "is an older statement of its group, which carries the one of … — its
  parties written as members of that day, nothing else", where rebuilds before said "not written — its group carries
  the statement"; INFO, so only in a log that shows it). The diff's line "former members of a group" lists them by
  issuer, party and day: Bio-Rad's Alice N. Schwartz until 2026-12-16 is expected, and the person and company nodes
  of such parties are new. The rosters (in force) and the groups' holdings do not change by it.
  **Since the rebuild after 2026-12-23 every Schedule 13D since December 2024 on a group's company is read** (option
  B1): by the SEC part of each company's scrape for its own groups, and by step 7's second pass, `group history`
  (`write-group-history`), for the rest. Its last line reads "Wrote the parties of N older 13D statements of M groups
  and K schedules about another share class (…, 0 companies failed, 0 requests lost)" — N counts the companies the
  replay did not read already, K the families' other schedules (findings item 358: Bio-Rad's and First Citizens' for
  Class B; 0 when the replay wrote them, since each company's scrape runs the same pass); "requests lost"
  above 0 means missing former members, named by the next run. On a copy of the 12-22b graph it gave 63 former
  members in 29 groups, beside the 7 there were: Vail Resorts' Robert Chapek and M. Ashton Hudson until
  2026-12-22, Bryce Roberts and Picabo Street until 2026-11-03; Newmark's Howard W. Lutnick until 2025-10-06. The
  pass takes three minutes more, longer when the bucket does not hold the documents yet (about a second each).
  Since findings item 276 a member without a CIK takes the one an older statement gives, where EDGAR's record of the
  number bears its name: eleven people (Nelson and Matthew Peltz, Peter W. May, Peter Thiel, Ajay Royan, Egon Durban,
  Bryant R. Riley, Caroline Cochran, Damian Beauchamp, David E. and Thomas E. Dolby) and one Trian fund stand under
  `sec:` ids instead of a uuid; Jennifer Stier's stated number is none of EDGAR's, so that entry stays without.
- **One schedule under two filers** (findings item 383, since the rebuild after 2026-12-29): Mid Penn Bancorp has one
  group, "Joint filing · Philip A. Norcross and 2 affiliates" with 10.1 % (statement of 2026-11-16), and the one of
  Susan D. Hudson with 9.69 % beside it is gone. Susan D. Hudson, General American Capital, LLC and Indiana Pacific
  General Trust are its former members, from 2025-04-03 until 2026-05-01; GAH Capital, LLC and GAH Capital Trust are
  members since 2026-05-01. One group fewer, and no other group's members change. No row of the company's table of March
  2026 stands beside the group either (General American Capital, LLC, 9.6 %: a party on the table's day). The
  contradiction "one Schedule 13D under two groups" has no case (one in the records of 2026-12-29).
- **One id on a company and a person** (findings item 341, since the rebuild after 2026-12-23): the diff names every
  id an Entity and a Person both carry, with "!" — a filer whose statements give two type codes, or an estate filing
  under the number of the one who died. On the 12-22b graph two: Bruce Schanzer and Warren Buffett / the Estate of
  Warren E. Buffett. Both are fixed: the section should be empty. The estate is a company node of its own without a CIK
  and holds 38.4 % of Berkshire since 2026-12-14; Buffett's own holding ends that day (`passed_to_estate`; the reason
  is in the snapshot's counts), and "Estate of William R. Berkley" is a company, no longer a person.
- **People who stood as companies** (findings item 381, since the rebuild after 2026-12-29): EDGAR's record of a filer
  tells a person, who gives a mailing address and nothing a company registers with. Two companies are people under the
  same `sec:` ids: Paul De Sa (0001901420, 0.0727 % of Cogent and now a seat on its board) and Paras Chitrakar
  (0001903923, 9.5 % of Dave Inc.'s Class A). "JOHN FICHTHORN" (0001411509) is written "John Fichthorn". The section
  "one id on a company and a person" stays empty. Another company gone beside a new person of the same id: read its
  record at EDGAR and name it in the verify.
- **13F managers who are people** (findings item 368, since the rebuild after 2026-12-29): the six trustees among
  Berkshire's 13F holders are persons under the same `sec:` ids, no longer companies — Michael J Puzo (0001053914),
  Kurt F Somerville (0001215208), Laurie J Hall (0001388382), Mark B Elefante (0001661535), Dennis R Delaney
  (0001661536), Yejiel Titiun (0002118914). Phase E's total does not move by it, and a percentage neither. One missing
  with its holding is the sample's churn; one that is a company again is a finding.
- **Names on a cover without what stands behind them** (findings item 382, since the rebuild after 2026-12-29): five
  co-filers lose a former name or a tax label, no figure moves: "FIG Blue LLC" (New Fortress), "AT&T International,
  Inc." (América Móvil), "Inversora Carso, S.A. de C.V." (New York Times), "INVESTOR GROWTH CAPITAL LIMITED" (Axcan) and
  "Atlantic Employers Insurance Company" (Cover-All); all but the first on ended holdings. No co-filer has an open
  bracket any more: "SHANGHAI ZHEYUAN INVESTMENT CENTRE (L.P.)" (ZTO), "The Jeremy Stoppelman Revocable Trust (the
  “Trust”)" (Yelp) …, and a footnote's mark is gone from two people and two companies at Barclays ("Abdul Aziz Al
  Ketbi", "PCP Gulf Invest 1 Limited").
- **The filer's own cover page** (findings item 379, since the rebuild after 2026-12-29): the pages of sister companies
  in a typed joint statement are told apart. No percentage moves by it. Five holdings name the sister among their
  co-filers where they listed the filer itself: Deer X & Co. Ltd. → Toast ("Deer X & Co. L.P."), D. E. Shaw → Eve
  Holding ("D. E. Shaw & Co., L.L.C."), Baidu → Quhuo ("Baidu Holdings Limited"), and the ended ones of SoftBank →
  UTStarcom and Capital International → América Móvil. Two group members bear the spelling of their page: "Warburg
  Pincus LLC" (sec:0001162870) and "GEI Capri VII, LLC" (sec:0001837181), in capitals before.
- **The persons are joined by one rule** (findings item 276, since the first rebuild with `app/same_person.py`): a
  writer knows a person by number or as its own source's entry at the same company, and the duplicate check joins the
  rest. Expected: about 31 more person merges in the log than before (SEC and Wikidata entries of letter for letter the
  same name at one company — Elon Musk, Sergey Brin), their node ids unchanged (`sec:`) — `MergeLog`, `MergeSnapshot`
  and `MergedId` grow by as many. Seats per source: a seat the SEC and Wikidata both state cites the SEC (7 cited
  Wikidata on the 12-22b graph). Carlos and Patrick Slim Domit (América Móvil) and Paul S. Levy (Builders FirstSource)
  one entry each. Two entries where there was one: Andrew Gould
  (Occidental / Saudi Aramco), Adebayo Ogunlesi (BlackRock / OpenAI), James G. Coulter (TPG's groups / Allogene, 2020)
  and James Healy (Vera and Jade / Avere) — no company or fellow party in common, so they wait for a human or for a
  filing that names them with both. Any other person who fell apart is a finding: the diff names them ("persons' names
  another number of entries bears"). The person counts and the review list move by these only.
  Rebuild 12-23 kept no list of its merges; `~/.cache/rebuild-2026-12-23/after-with-merges.json` is its `after.json`
  with the log read from dev the morning after (121 persons, 569 entities) — compare the next rebuild with that file.
  Of its 63 persons with lines from both the SEC and Wikidata 30 had a merge in the log and 33 none; each must still be
  one entry, now with a merge.
- **The table pass in two steps** (findings item 249, since the rebuild after 2026-12-16): step 7 opens with
  `table statements` (`write-table-statements`), whose lines are the "N statement holders written — 13D/G filed
  since its …" and "… filed before its …" ones and whose summary reads "Wrote N holders of 13D/G statements filed
  since their issuer's table and M of statements filed before it"; `close-absent-from-table` then reports 0 (or a
  few, for the issuers whose index of filers was lost in the first step) of both and the same closings and table
  rows as before. The calls and minutes of the old one step are split over the two (`7 table statements`,
  `7 close-absent-from-table`) — compare their sum. The securities bridge, now after the statements, should attach
  the ~20 issuers a dry run found on the 2026-12-16 graph (`~/.cache/findings-249/bridge-dry-1216.txt`); a dry run
  after the rebuild (`manage.py gleif-isin-bridge`, flags on) should find none of them left.
- **The persons a filing proves** (findings item 276, step 7's `persons a filing proves`, `prove-persons`, after the
  person dedup): two entries of one name at two companies are joined where a filing of one company gives the person a
  post at the other; the step prints each with the filing and the sentence, and the last line "Joined N persons a
  filing names with both companies (N pairs asked about, 0 lost to the network, 0 left for the next run)". Expected:
  Nelson Peltz, Judith McKenna, Amin Nasser, Vishal Sikka, Lynn Elsenhans, and Andrew Gould and Adebayo Ogunlesi where
  the one rule for person merges has left them apart. About 80 EDGAR requests. Read every sentence it prints: one that
  does not say what it should is a finding. "lost to the network" above 0 means pairs nobody asked about.
- **A percentage of another security** (findings item 239, since the rebuild after 2026-12-17): the SEC writer
  marks a holding whose class is one fund of an umbrella trust, preferred shares or debt (`security_kind`); the
  snapshot counts them (`owns_security_kind`: about 50 — preferred 30, fund_series 19, debt 1 on the 12-17 graph)
  and the over-100 check leaves them out. Rebuilds before it have no such count.
- **A count its own percent contradicts** (findings item 289, since the rebuild after 2026-12-21): the 13D/G
  reader marks a statement whose count and percent lie a hundred times or more from the issuer's own count of the
  class, where another holder bears that count out (`count_contradicts_percent`; the log line "… which the issuer's
  own count of the class contradicts; stored as filed and marked"). The snapshot counts them
  (`owns_count_contradicts`: 4 expected — Link Co → Kraft Heinz, San Bernardino County Employees → Kayne Anderson
  BDC, Richard F. Bunch III → TWFG, Ranger Investment Management → Excelerate Energy) and the over-100 check leaves
  them out. Stakes do not change; Kraft Heinz's total falls
  by Link Co's 10 %. A holding marked by the replay and written again by the table pass keeps its mark.
- **A percent stated as a ceiling** (findings item 291, since the rebuild after 2026-12-17): a text cover's
  "Less than 5%" is stored with `stake_is_upper_bound` on the holding, its claim and its history row; the snapshot
  counts them (`owns_upper_bound`: 7 expected on the 12-17 graph — UBS and SAC on Baidu, Columbia Wanger on Cogent
  and Pool, SAC on Domino's, Citadel on Great Basin, Athena on Delta) and the over-100 check leaves them out.
  Columbia Wanger → Pool is under 5 % as filed now, so the table pass no longer closes it: it stays open.
- **The statements older than the table** (findings item 296, since the rebuild after 2026-12-18): `table statements`
  reads the newest 13D/G of EVERY filer of the 410 days before an issuer's table, not only of those EDGAR's index
  names as the table does, and an older Schedule 13D when its cover names the holder of an uncovered row — so the
  "… filed before its …" count grows (about 700 more holders on the 12-17b graph by a read-only replay, ~/.cache/findings-296/guard.jsonl: 460 of them under 5 % as filed, 50 the table pass then ends, 31 from an older 13D; about 1,500 statements and 400 index requests more) and the index is asked for every table. A voting group or a
  13D holder that was "filed since" the last table must still be there after the issuer's next proxy: Dolby's
  family group (Dagmar Dolby and 9 affiliates, lost in 12-17b) is back, First Trust Portfolios' 13G on Dolby is a
  statement again, not a table row of "First Trust Advisors". What the table does not name, the table pass ends
  (`not_in_issuer_table` grows with it). The log lines no longer end in ", which names them".
- **A table that names a parent by its old filer's name** (findings item 469, since the rebuild after 2026-12-29): a
  row "BlackRock, Inc." is the holding of the BlackRock of today where only the old one (CIK 0001364742, BlackRock
  Finance, Inc. since 2024) has a 13D/G; the old statement ends on the day the table speaks as of
  (`reported_by_parent`). The pass says per issuer "N of them by the name an older 13D/G was filed under — its filer
  is their subsidiary now, and its holding is closed", and so does its summary. Expected, by a run on a copy of the
  2026-12-29 graph: BlackRock, Inc. has 93 holdings more (DEF 14A, Ingles Markets' 10-K/A), Bancorp 18.7 % (the old
  statement said 14.6), Annaly 7.8 (11.4), eBay 9.86 (8.5); of the old filer's 102 open 13D/G holdings seven stay (News
  Corp, Berkshire, Republic Airways, Barclays, Sony, Baidu, América Móvil: no row names the parent, or there is no table).
- **No company without a line** (findings item 369, since the rebuild after 2026-12-29): the table pass writes a holder's
  company with its holding, not before, and Wikidata's CIK is no pointer when the number's record bears another name.
  Expected: the SEC companies tied to nothing go from 28 to 6 (four of the scrape list, two of Wikidata's), and the
  contradictions' rule "company tied to nothing" loses 22 cases.
- **Two companies in one cell** (findings item 466, since the rebuild after 2026-12-29): State Street
  (lei:549300ZFEEJ2IP5VME73) holds Southwest Airlines, from its 13G/A of 2024-01-30, for the proxy's table names it in one
  cell with a subsidiary; Harris Associates → First Citizens carries the table's voting power, 3.45 %.
- **A 13G that states its figures in Item 4 alone** (findings item 465, since the rebuild after 2026-12-29): CIBC Private
  Wealth Group (sec:0001298088) → Infinity Natural Resources, 3.55 % (4.58 filed), dimmed as a last report.
- **Whom an ownership table may end** (findings item 386, since the rebuild after 2026-12-29): a company's first scrape
  hands the table's rule the directors and officers it has just read, and a person's or a group's holding is judged
  only by a table that shows the company's own people, or where these are known from filings of their own. Expected:
  Severin Hacker → Duolingo (7.6 %) is open, Pierre Omidyar → eBay ends 2026-04-30 `not_in_issuer_table`, Carlos Slim
  Helú → New York Times stays ended; State Street's 5.5 % and BlackRock Finance's 8.0 % of Berkshire stay open and
  carry no `until_reason` any more. No open holding of the snapshot has one.
- **A parent's report corrects the table's day** (findings item 392, since the rebuild after 2026-12-29): the old
  BlackRock's holdings of Tesla and of Franklin Templeton end `reported_by_parent`, on 2026-09-30 and 2026-03-31, however
  often the two were scraped; before, "not in the issuer's table" on the proxy's day when a scrape came before
  BlackRock's subsidiary list. "N closed — reported by the holder's parent, or in a joint report" counts these corrections too.
- **What an insider held of a company taken over** (no number, since the rebuild after 2026-12-29): a Form 4's holding
  ends with its class as a 13D/G's does. Expected: three more holdings `class_ended`, James Kevin Scott → LinkedIn
  (2016-12-08), Jonathan S Halkyard → NV Energy (2013-12-20) and Jean Schmitt → AuthenTec (2012-10-04).
- **A post that was read twice** (findings items 468 and 472, since the rebuild after 2026-12-29): the replay reads
  some companies more than once (the panel refreshes, the retries), and a second reading wrote an ended post once more,
  took the filing of its end off its claim, or put an SEC link under Wikidata's name. Three rules of
  `contradictions.py` look for it: "one seat ended twice", "seat ended without the record of its end" (Craig C. Conti
  at Verra Mobility on 2026-12-29) and "one source's name over another's link". Expected: no case of any.
- **A company under its present name** (findings item 371, since the rebuild after 2026-12-29): a company that only
  other companies' statements name is asked for at EDGAR before it is written, and bears the name in force with its
  former ones dated. Expected: 107 companies are called something else than on 2026-12-29 (91 had given that name up, 16
  stood under a cut name or a security's title): lei:549300BIJKT86CPCKK96 is "Match Group, Inc.", no longer
  "IAC/INTERACTIVECORP", sec:0001575189 "Match Group Holdings II, LLC", sec:0000093859 "OBH Inc.", sec:0001726173 "Biglari
  Holdings Inc.". About 700 more carry former names. The calls by step show up to 2,400 more requests for the filer record.
- **An item that states another company's LEI** (findings item 429, since the rebuild after 2026-12-29): Vale's Wikidata
  item is on Vale S.A. (lei:254900SMTWBX7RU2SR20: Q583268, the logo, vale.com, founded 1942, the aliases CVRD and Doce
  River Valley Company), and VALE in France (lei:969500FCQ8OA16R17V29) is gone, one company fewer: nobody else named it.
  `grep "the LEI is set aside" <kit>/rebuild.log` should name Vale alone; another company there is to be looked at.
- **Whose a label is** (findings items 430 and 475, since the rebuild after 2026-12-29): América Móvil's Wikidata item
  (Q482267, no LEI and no CIK) is on a node of its own, wd:Q482267 "América Móvil", with the logo, the website, founded
  2000 and the two seats Wikidata states; América Móvil B.V. (lei:724500AVF7ZU7L61BL70), which had them, keeps what GLEIF
  says. One company more, and no other item on another node.
- **A revenue in its own currency** (findings item 477, since the rebuild after 2026-12-29): all 69 companies with a
  revenue have `revenue_currency` and `revenue_as_of`, 24 of them another currency than USD (EUR 6, RUB 4, JPY, CHF, KRW
  and CNY 2 each …). Nine amounts are another statement's: Baidu, Carlsberg, Inditex, Hyundai Motor (was 117.61), Alibaba
  (137.3 bn USD), Unilever, Leverhulme Trust, Ameriprise, YouTube. Google LLC has 53,600 employees (2014), no longer
  Alphabet's 187,000. Wikidata changes daily, so a newer year is no finding.
  `grep "figures query failed" <kit>/rebuild.log` should find nothing: such a company has neither figure.
- **The nationalities of the UK register** (no number, since the rebuild after 2026-12-29): two people on dev read
  another one, Nelson Peltz `US` (was "Citizen Of Usa") and Corneth Aiyefemi Bart-Williams `SL` (was "Sierra Leonean").
  No nationality in the snapshot is an English word any more except a slip of the pen.
- **Several values of one rank on Wikidata** (no number, since the rebuild after 2026-12-29): nobody is picked at random
  any more. Four people name both birthplaces (Neal Mohan "Lafayette / Lucknow", Alistair Darling, Paul M. Nakasone, Ma
  Huateng), and five have another portrait (William Lever, Asaf Rappaport, Steve Wozniak, Robert Bosch, Steve Jurvetson).
  From then on these fields change only when Wikidata does.
- **"No unissued share" needs a total that proves it** (findings item 260, since the rebuild after 2026-12-29): the
  stored answers about what a 13D/G's count is made of are checked by one more rule. Expected: four holdings as filed
  again, Integrated Core Strategies → Immunic 4.3 (was 4.3815) and → Better Home 4.4 (4.3528), Millennium Management →
  Whirlpool 5.3 (5.3244), D. E. Shaw & Co, L.P. → Sweetgreen 5.1 (5.0983). And a count with a part of a share is found
  in its sentence (no number): Jane Street Group → Strive 5.6289 with 5,180,671 shares held (7.5 as filed before), Vivo
  Opportunity Fund Holdings → Pasithea stays 9.99 with 338,614 held.
- **What a group filed** (findings item 391, since the rebuild after 2026-12-29): a filing group's holding whose
  percentage was divided again carries `filed_stake_percent`, `shares_outstanding` and `denominator_date`, as a holder's
  does. The percentages are the same as before. In the records: `^OWNS ~ GROUP` with those three fields new.
- **The class on a typed cover** (findings item 364, since the rebuild after 2026-12-29): a statement from before
  December 2024 gets its class title from every place a cover prints it. Of about 1,680 typed holdings 190 bear another
  `share_class` ("COMMON STOCK" at FMR's, where there was none; no more "-----" in front at UBS's). Two current ones are
  divided by today's share total for the first time: FMR in Reinsurance Group (8.46 as filed) and RH (15.0). The
  statements a later one has ended keep the figure as filed (The Vanguard Group's 31 of February 2024). Bank of New York
  Mellon in Barclays is `debt`, América Móvil in Nortel Inversora `preferred` (both dimmed).
- **A typed statement's percentage of today's class** (findings item 473, since the rebuild after 2026-12-29): a 13D/G
  typed before December 2024 that is still current is divided by the class's newest total, as the later ones are.
  Expected beside the old BlackRock's, which item 469 ends: 84 holdings with another percentage, 34 of them by more than
  half a point (JoeBen Bevirt → Joby 9.72, 13.56 filed; Amgen → Neumora 18.74, 23.2; Viola → Teads 6.68, 12.7; State
  Street → Bancorp 7.67, 6.3; Berkshire → Kraft Heinz 27.47, 26.5), each with `filed_stake_percent`; State Street →
  Southwest 8.34 (6.82 filed). StakeHistory grows by two rows for each. Super Micro's and Lam's BlackRock, Sweetgreen's
  founders and Smith Douglas stay as filed. No holding of a structured statement changes by it.
- **The table's voting power** (findings item 176, since 2026-12-02): step 7's table pass keeps the voting power
  an issuer's table states for a holder with a 13D/G of its own — per issuer "N holder(s) of a 13D/G carry the
  voting power its DEF 14A … states", and in the summary "N holder(s) with a 13D/G of their own carry the voting
  power their issuer's table states" (about 115 expected at the multi-class companies, more with the others);
  the snapshot's claims of filing DEF 14A grow by as many. No stake changes.
- **The share of the whole company** (findings item 176, since 2026-12-02): the finishing step
  `mark-company-shares` prints one line per issuer it set or cleared and a summary ("N issuer(s) … M with several
  classes of ordinary shares (U of unequal weight, left out): K holding(s) set …"); the snapshot counts the holdings
  that carry the value (`owns_company_share`), those that are "at least" that, and those with another class beside
  them, by the holder's list or by a second 13D/G (items 474 and 375). An issuer "of unequal weight" (Berkshire,
  Biglari) gets none on purpose; "not read" above 0 is the network — those issuers keep what they had, which after a
  rebuild is nothing.
- **What the holders' own lists say** (findings items 283, 493, 474 and 252, since the rebuild after 2026-12-30): the finishing
  step `mark-own-lists` prints one line per holder whose list says something, one per holding it ended or gave its old
  mark back, and four sums: statements that have run out, statements in force that are older than the list, other
  classes, shares not issued yet. The snapshot counts them (`owns_own_list`, `owns_counts_unissued`). "not read" above 0
  is the network. Lists come out four times a year, 45 days after the quarter: a rebuild after such a day shows other
  figures and other ends, which are no finding.
- **The deals beside a risen share total** (findings item 257, since the rebuild after 2026-12-19): the last
  finishing step, `mark-share-deals`, asks EDGAR's index for every issuer whose share total stands a tenth or
  more above what its holders' statements divided by (115 on the 12-19 graph — a quarter until 2026-12-20, then 61; the filer record, an 8-K and up to
  six index pages each) and prints one line per issuer it wrote and a summary ("N issuer(s) with recalculated
  holdings, M whose share total rose by a tenth or more: K share merger(s) with the other company named, L other
  completion(s) reported"). A dry run on the 12-19 graph: 585 issuers, 115 risen, 15 mergers (Skyworks + Qorvo,
  MasterBrand + American Woodmark, Omnicom + Interpublic, Columbia Banking + Pacific Premier …) and 21 other
  completions at 29 issuers (`~/.cache/findings-309/dryrun3.out`) — fewer where holders have filed anew since. The snapshot lists them (`sec_deals`) and the diff's section "reported deals beside a
  risen share total" compares them. "not read" above 0 is the network: those issuers have no list after a rebuild.
- **The estimates across a share merger** (findings item 309, since the rebuild after 2026-12-20): the last
  finishing step, `mark-merger-estimates`, gives a holder with a 13D/G statement on BOTH companies of a share merger
  (`sec_deals`) an estimate of its holding of the merged company beside the recalculated percentage — one line per
  holding ("MasterBrand, Inc. ← BlackRock, Inc.: 9.5105 % recalculated, about 15.07 % with its 15.0 % of AMERICAN
  WOODMARK CORP (merger of 2026-05-28)") and a summary ("N issuer(s) with a reported deal or an estimate: M
  holding(s) given an estimate across a share merger …"). A dry run on the 12-19 graph gave 4 (BlackRock →
  MasterBrand, BlackRock and Vanguard Portfolio Management → Skyworks, Dimensional → WesBanco;
  `~/.cache/findings-309/dry309.out`) — fewer once those holders have filed again. The snapshot lists them
  (`merger_estimates`), the diff's section "estimates across a share merger" compares them, and the over-100 check
  adds a holder with its estimate. It reads the issuer's share counts, the target's index of 13D/G filers and a
  statement or two per holder.
- **Last reports said in words** (findings item 390, since the rebuild after 2026-12-25b): a Schedule 13D that says
  in a sentence that its parties fell to 5 % or less dims its holding (`stale_reason = final_report`), as the 13G's
  box does. Expected: about 77 holdings newly dimmed — 47 groups, 30 holders, 62 companies on the 2026-12-25b graph
  (John C. Malone → Liberty Media, Donald E. Graham → Cable One, Barry Diller → Expedia, Naspers → Trip.com, SoftBank →
  SoFi) —, none closed; the companies' totals fall by them. StepStone's group of 2025-09-18 must NOT be one: two of its
  parties hold 6.0 and 5.2 % (needs item 376's figure for the group).
- **The votes of a filing group** (findings item 378, since the rebuild after 2026-12-25b): a 13D group's holding
  carries its percentage of the class in `bloc_percent`, and in `voting_power_pct` only what the issuer's table states;
  the log line of the table pass "N holder(s) of a 13D/G carry the voting power …" counts the groups too (about 25
  more). The snapshot has a second list, "over 100 % of the votes". TKO, Symbotic and Bio-Rad, over 100 until then, must
  NOT be on it. Rebuild 2026-12-27 had seven, that of 2026-12-29 the same and Plains GP: Pagaya (three founders, as its
  own table states them), Avere and Fulcrum (statements from before and after a financing), and those of the next
  paragraph. Dick's is off it.
- **Votes that are none** (findings item 398, since the rebuild after 2026-12-29): a holder's percentage stands as its
  votes only at a company whose cover (a 20-F's too) and ownership table know one class, and only for the company's own
  shares. Of the eight companies over 100 % of the votes on 2026-12-29 five must be left: Wolfspeed at about 103.5
  (117.8 before; both readings now take the shares held), Immunic about 109, Avere, Fulcrum and Pagaya. Franklin BSP
  Realty, Plains GP and Mobileye must NOT be on the list. In the records `share_classes` is new on 43 foreign companies
  (Baidu, Sea, KE, ZTO, Nu Holdings …), `votes_by_class` true on about 150 (new to the app at Expedia, Restaurant Brands,
  ADT, IREN, Mobileye, Forward Air, LENSAR, GitLab, Redwire, RealLoys, Seer, LinkedIn, Liberty Media, Liberty Live, Plains
  GP), and four holdings more are `preferred`: Security Benefit Life on Franklin BSP's Series H, and KKR, Soros and Hudson
  Bay on Box's Series A. No percentage changes.
- **A family's votes once, and its names** (findings item 399, since the rebuild after 2026-12-26b): the check of the
  votes knows a group's parties by their nodes too (`MEMBER_OF` in force), as the app does. América Móvil, at 102.56 % in
  that rebuild, must NOT be on the list "over 100 % of the votes" (100.5, within the tolerance). Whichever entry a merge
  kept, the persons stand as "Patrick Slim Domit", "Carlos Slim Domit", "Paul S. Levy" (Builders FirstSource) and
  "Noubar B. Afeyan" (Foghorn, Seres), their other spellings among the aliases.
- **Places in a filer's spelling** (findings item 410, since the rebuild after 2026-12-26b): 24 subsidiaries without a
  country get one ("U.K." at Infosys and Dick's, "Victoria" at Verra Mobility, "Saipan, NMI" at LVMH …), and three are
  companies of their own that stood on a namesake abroad: BASE life science Ltd. (GB, on the Swiss AG), General Alumina
  Jamaica Limited (LC, on the US Inc.) and LVMH's DFS Group Limited in Bermuda (on the US one). Infosys' "Infy
  Consulting Company Ltd" is lei:254900CW31RVXO73W158 every time, so the count of EX-8.1 no longer swings by one.
- **What a 13D group holds together** (findings item 376, since the rebuild after 2026-12-25b): a group's
  `bloc_percent` is the total its statement states, else its largest party's row, no longer the row of who files.
  Expected: 48 of the 249 groups of 2026-12-25 higher by half a point or more, none lower by more than a newer share
  total makes it (First Citizens B 66.87 and A 24.89, LENSAR 55.9, Lexicon 51.1, América Móvil 51.0, IPG 34.3, Wendy's
  16.25, Forward Air's Ridgemont 16.5; QXO's stays near 27.6: divided again), and the Gabelli companies back, by a run on
  a copy of the 2026-12-25b graph at Tredegar 21.1, L.B. Foster 10.2, Biglari 6.5, Tennant 6.0, Lennar 5.5, Matthews 5.0
  (as filed 20.98, 10.17, 6.49, 6.0, 5.49, 5.02), Televisa 5.46; Herc's 4.8 is ended by its table (findings item 397).
  Black Rock Coffee's Viking Cake group must be ENDED on 2026-11-02, when its last party left by a statement of her own.
- **The two whole-graph checks** (findings item 97), printed by step 8's snapshot and kept
  in `after.json`: the companies whose disclosed stakes add up **over 100 %** (as the panel
  sums them in its OWNERSHIP reading — a holding with a share of the whole company counts with that, not with its filed percentage of one class (`app/stake_views.py`, item 176, since 2026-12-03: Smith Douglas, Infinity Natural Resources, Symbotic and NET Power were on the list for their filed class percentages alone and should be gone); a 13D/G holding whose count is known to hold shares still to be issued counts with the shares it HOLDS (`held_percent`, item 253 option B, since 2026-12-14: Wolfspeed stood on the list at 108 % and should be gone); an indirect owner beside a direct one and a 13D/G holder controlling another owner
  are not added, items 101/102, the app's own `_looked_through`; nor is a stale holding, item 171 — the list of 2026-11-27 had Dick's and Wolfspeed only through them) and the **ownership cycles** (self-loops included). The diff's last two sections
  show them gone / new / changed against the last rebuild. Every new one is a finding or a
  known case the verify names (the bank ring Berkshire ↔ BofA ↔ Wells Fargo … is real
  13F/13G cross-holding); one gone is a fix to confirm. Baseline 2026-11-10: 6 and 3.
- **The records that contradict each other** (the user, 2026-12-28; since the rebuild after 2026-12-27): step 8
  prints every rule that has a case, with its number and an example, and the diff's section of that name says
  which cases came and went. A NEW one is a finding or a known case the verify names; one gone is a fix to
  confirm; what stays is not looked at again. Baseline 2026-12-28: 153 cases of 12 rules, 88 of them companies
  tied to nothing. Most of the others are what the sources say themselves (9 seats at Alphabet from Google's
  days, 10 holdings of Altaba that ended with it); what is unexplained stands in findings item 418.
- **Every record, field by field** (findings item 393, since the rebuild after 2026-12-27): the last thing to read
  in the verify, for what no other section names — a percentage, a day, a name that changed under the same id.
  `grep "^OWNS ~" <kit>/after-changes.txt`, `"^Person ~"`, `"^Entity ~"` first. Between 12-26b and 12-27 it was 743
  lines: 413 persons with nothing but one fix's new `name_basis`, then that round's other fixes, Berkshire's 13F sample,
  Wikidata's own edits and three findings (444, 445, 446), one of them a side effect no other section showed.
- **The issuer's own share count** (findings item 254, since 2026-12-13): every reading of an issuer's 13D/G
  statements — the scrape and both calls of step 7's table pass — asks EDGAR's concept API for the issuer's
  share counts (one or two requests each, a cover more for a company with classes), so the calls by step show
  a few thousand more of that kind. The log line "the issuer counts N shares of '<class>' as of <day>; the
  class's total" names each class it decided; more holdings carry a `denominator_date`, and it is the day of
  the issuer's count, not of another holder's statement.
- **Timings** (the user, 2026-11-11): each step's duration is in the kit folder's
  `timings.tsv` and the table at the end of the log — the import split into 2a GLEIF and
  2b UK PSC, every replay phase (`6.A run-all …`, `6.C Exhibit 21`, `6.C2 Exhibit 21
  history` …), every command of step 7 (`7.table statements`, `7.securities bridge`,
  `7.successions after the replay`, `7.close-absent-from-table` … — findings item 278; rebuilds before
  2026-12-17 have step 7's one number only) and, for the run-all phases, each source's share (`6.A … · sec_edgar`,
  `· wikidata`; run-all's per-source `seconds`). `after.json` keeps them and the diff's
  last section compares them with the last rebuild — report the big ones in the verify.
- **Calls by step** (findings item 135): the table "Calls to the outside sources, by step" at the
  end of the log and the diff's last section — EDGAR's requests per step, with what was asked most
  (the filer record, a filing document …). A step that asks far more than last time, or one pass
  asking for the same kind of record thousands of times, is where a request can be saved.
- Then `/finding verify` against the last rebuild's `after.json`; record the run (times,
  counts, lessons) in the memory `reference-rebuild-from-agent`.

## Timings and lessons
- 2026-10-31b: 165 min (import ~25, replay ~140; 161 companies at 60–80 s). A replay phase
  that is far slower than the last one is worth a look.
- The import alone is ~25 min with a warm geocode cache, ~50 cold (Nominatim 1 req/s).
- The GLEIF RR golden copy carries almost no ended relationships; history comes from step 4.
- The replay forces `SCRAPER_ENABLED`/`SCRAPER_SEC_EDGAR_ENABLED` on: the backend `.env`
  has them off, and a defaulted setting refused every scrape (2026-10-26).
- A crash in finish-import after the merges ran (2026-10-31b, #505's new row shape) needed
  the accounts restored by hand; when a CLI printer meets a new row shape, test it.
- Edge counts: count with Cypher `MATCH`, not SQL `in.id`/`out.id` (0 rows).
- Every vertex type that owns an edge needs a stable name in the snapshot: the diff named
  an edge end by the Entity/Person lists only, and the 37 VotingGroup-owned edges read as
  gone + new at every verify until the groups were dumped with their rosters (item 56).
  A new vertex type with OWNS edges goes into `snapshot.take` and `diff_snapshots.names`.
- A `manage.py` step that reads a register is gated by the scraper flags, and `owlgraph_env`
  exports the backend `.env` where they are off: step 7's `dedupe-entities` never ran its
  SEC/LEI bridge in any rebuild ("Merged 0 entities across 0 shared-id groups" every time),
  while the replay forced the flags for itself (lesson 2026-10-26). A step that should read
  EDGAR or GLEIF gets the flags on its own line (findings item 70, 2026-11-06); compare its
  output with the server's ops run, which has them on.
