# Lessons: Tests

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [What a test must drive](#what-a-test-must-drive)
- [Fixtures and test state](#fixtures-and-test-state)
- [Silent passes](#silent-passes)

## What a test must drive

- [ ] **Unit tests mock the network** — fixtures captured from real payloads, not invented
      ones. Cover: not-found, auth failure, the happy path, and the person/entity split.

- [ ] **Anything that writes gets an integration test against a real ArcadeDB.** The
      mocked suite has passed while the Cypher was broken more than once; dialect and
      result-shape bugs only surface against the real engine.

- [ ] **Drive the WRITE path, not just the mapper.** A pure mapper computing a field
      proves nothing about storage: the PSC mapper carried `register_id` for weeks while
      the writer's parameter list silently dropped it, and every mapper unit test stayed
      green. At least one integration test must run record → writer → real database →
      read the fields back.

- [ ] **A new step that feeds a shared output is tested through every consumer of it.**
      #505 added PSC rows to the dedupe bridge's result. Their shape (`psc_id`,
      `evidence`) differed from the EDGAR rows' (`cik_id`, `source_url`), so the
      `manage.py dedupe-entities` report raised `KeyError`: the merge had already run,
      but finish-import stopped before geocoding, the search rebuild and the replay, and
      rebuild 10-31b had to be run again (#508). Every unit test was green — they mocked
      the printer. Test the command and the report that print the rows, not only the
      function that makes them, and count an end-to-end run of the import chain as part
      of verifying a new step.

- [ ] **A fixture must pass the reader's own gates, like a real document.** The
      combined-filing tests were written with four rows and the indent-tree
      acceptance gate rejected them. The fix is a fixture with enough realistic
      rows (a padding branch), never a loosened gate or a test-only flag. And when
      several fixes leave one base at once, give each its tests in a new file and
      its doc bullets in different places, so the PRs merge in any order (two
      edits to one "Open" bullet conflicted).

- [ ] **Preview with real identifiers.** A seeded preview with a made-up company number
      sent the register link to a 404 and the first review round was spent proving the
      link format right (Wienerberger Ltd is 05299520, not 01010101). Seed the real
      number of anything the panel links to, and restart the preview backend after a
      backend change — the frontend's fallbacks hid a field the old process did not
      serve, and the reviewer saw "still showing the name".

- [ ] **A stand-in answers for the database, never for the rule.** `conftest.py` replaced the
      three functions of the sign-in limit by a copy of them, in every test, the integration
      tests included. The copy did not have the mistake the real ones had (every new key began
      with one shared list), and a test that looked in the real database for counters left over
      passed because none was ever written. From August to December 2026 nothing was red. Since
      then `rate_limit_rows` answers the three statements, the real functions count, and an
      integration test counts in its own database. Put a fake at the last line before the
      outside world, and see that a test for "nothing is left" finds something first.

- [ ] **A guide is followed by a machine, or it goes stale unseen.** Nobody who works on the
      project sets it up again. The README's start guide never said to create the database, and
      whoever followed it got an API in which every search ended in an error, behind 657
      warnings none of which named the reason (findings item 447, noticed on 2026-12-28 by
      following it in a fresh clone). CI's job `Start guide` now runs the README's own lines, not
      a copy of them, and checks what they promise. Written steps somebody else has to take get
      the same: read them out of the document and run them, and check the result a reader would
      look at.

## Fixtures and test state

- [ ] **Fixtures that enumerate edge properties assert against the schema.** The
      edge-parity tests enforce `set(sample) == set(OWNS_PROPS)`, so adding a property
      updates the fixtures — that friction is the feature.

- [ ] **Placeholder values use reserved domains** — `example.com`, `.test`. A made-up
      "real-looking" address has bounced actual email.

- [ ] **Mocked suites must not reach a database.** When code under a mocked test grows a
      query, stub `app.db.arcadedb.run_sql` — a suite that quietly hits a real server is
      no longer testing what it claims, and repeated failed auth locks ArcadeDB out.
      A shared helper called from a mocked module must use that module's
      `run_command` (pass it in), not import its own. **Enforced since findings item
      52:** a unit test (anything outside `tests/integration/`) that sends a request
      to the database is refused and FAILS at teardown, naming the code that sent it
      — 72 tests had been sending 162 requests, nearly all swallowed by best-effort
      helpers (claims, stake history, seat rules, freshness stamp, stored-entity
      lookup), so they passed while reading nothing. Use the `fake_arcadedb` fixture
      (records every statement, answers `[]` or what `respond()` scripts), or mark a
      deliberate request `@pytest.mark.allow_db`.

- [ ] **The developer's own settings are test state too.** The suite read `backend/.env`. CI
      has none, so there the defaults held; with a plain copy of the example, which switches
      Wikidata off, 17 tests failed on a new computer (findings item 447, 2026-12-28).
      `tests/conftest.py` now leaves the file out before it loads any other module of the app. A
      test that needs a setting sets it itself.

- [ ] **The date is test state too: a test whose answer depends on today names its day.** Two
      posts in `test_departure_reader_it.py` end on 2026-12-31, and the page shows a post only
      until its end. The test was green on 30 December; the next morning it was red on every
      branch, without a change to the code. A share count of 2026-06-30 in `test_sec_13f.py`
      would have turned fifteen months old on 2027-09-24. Set the day where the rule asks for it
      (`monkeypatch.setattr(edge_filters, "today", lambda: "2026-11-02")`), hand it to a function
      that takes one (`on="2026-08-12"`), or take an end no run reaches (2999-02-11). To find such
      tests, run the suites with the computer's clock set ahead.

- [ ] **A module cache is test state — fix its start in `tests/conftest.py`.** A
      writer that reads a cached lookup through `db.get_session` (the source data-mode
      cache behind `edge_writes_suppressed`, 60 s) reads it through the test's mock when
      the cache is cold, and a test counting `session.run` calls then passes only after
      an earlier test warmed it (findings item 43: three writer tests failed alone). Give
      every new module cache an autouse fixture beside `legal_identity_caches` /
      `source_mode_cache`, and run a call-counting test alone once
      (`pytest <nodeid> -p no:xdist`) before trusting its count.

## Silent passes

- [ ] **Mutation-check the silent failures.** Break the country filter, the dedup key, the
      credibility comparison: if the suite still passes, the test is decorative. The
      failures worth this treatment are the ones that look like success. When judging a
      mutant, compare pass/fail **counts**, never whole summary lines (they embed the
      runtime and match nothing, marking every mutant "killed") — and a mutant nothing
      kills sometimes means the code has a redundant guard to delete, not a missing test.
      Run mutants with `PYTHONDONTWRITEBYTECODE=1` and `__pycache__` cleared: a
      mutant of the same length (`if since:` → `if False:`), written and restored
      within one second, survives in the bytecode cache and fakes every later
      result. Run the unmutated suite again at the end. A mutant that loops
      forever needs a per-run `timeout`, and stopping a hung run means killing
      its exact PID, never a `pkill -f` pattern (it matched the shell itself).

- [ ] **The no-network guard turns a fail-open check into a silent pass.** A check that
      asks a source and lets the write stand when the source cannot answer (the SEC
      name-match guard, 2026-10-29) is never exercised by a test that forgot to mock the
      call: the guard raises, the check catches it, and the old behaviour passes. Mock
      the call explicitly in every test of the check, assert it was (or was not) made,
      and write one test for the fail-open answer on purpose.

- [ ] **Patch a name in the module that defines it, and call it through that module.**
      `runner.py` once passed on some forty names it did not use itself (the write layer
      from `graph_writer`, the SEC writers from `sec_writer`), so the split runner modules
      called `runner._upsert_owns_sec(...)` and the tests patched
      `app.scraper.runner._upsert_owns_sec`. It worked, and it hid where a function lives:
      a name bound by `from x import f` in a second module is not touched by a patch on
      the first, and such a test passes while testing nothing. The rule since 2026-12:
      code calls `sec_writer._upsert_owns_sec(...)` and a test patches
      `app.scraper.sec_writer._upsert_owns_sec`. The database, the settings and the
      source switches followed on 2026-12-26 (findings item 408): nothing is reached
      through the runner any more. When moving patch targets, prove they
      still bite — disable the call on the old and the new tree and compare the number
      of failing tests (11 and 11, 8 and 8 for the two write calls checked).

- [ ] **A module imported for the first time under a patch keeps the stub.**
      `maintenance.py` binds `run_sql` when it is imported. The securities bridge's unit
      tests patched `app.db.arcadedb.run_sql` and, inside the patch, ran code that
      imports `maintenance` — for the first time in that process when the file ran
      alone. The module bound the stub and kept it after the patch ended; four
      integration tests run after it in the same process asked the stub, not the
      database (findings item 293). The whole suite passed, because another test
      imported the module first: the result hung on the order of files. `tests/conftest.py`
      now imports every module of the app before the first test (`import_the_app`) and
      fails the run when a module still holds a mock at its end
      (`no_stub_outlives_the_run`). When a test passes alone and fails in company, or the
      reverse, look at what was imported, and when, before looking at the data.

