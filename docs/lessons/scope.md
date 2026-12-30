# Lessons: Scope, licence and personal data

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Licence and purpose](#licence-and-purpose)
- [Personal data](#personal-data)
- [Public reads and deletion](#public-reads-and-deletion)

## Licence and purpose

- [ ] **The data licence permits use and redistribution.** MIT/Apache-compatible or an
      open government licence. A source that forbids redistribution cannot go in the graph
      at all — the graph is published, and federation ships it to peers.

- [ ] **Attribution requirements are recorded**, in `KNOWN_SOURCES` and in
      `scraper-plugin-guide.md`'s licence section. Some licences (ODbL, CC-BY) require it
      on display, not just in a file.

- [ ] **You can say what this source is authoritative for.** "Company registrations in
      Ireland" is an answer. "Company data" is not, and it is how a low-quality source ends
      up overwriting a register.

- [ ] **Its `credibility` and `quality` band are decided** (`sources.py`): `statutory` >
      `official` > `aggregated` > `community`. The number decides who wins a name conflict,
      so pick it against the sources already there rather than in isolation.

## Personal data

- [ ] **Personal data is justified before it is stored.** Officers and beneficial owners
      are natural persons. Take what identity resolution genuinely needs and no more, and
      if the fields differ from what is already stored — a full birth date, a home address
      — say so in `pamten-legal` *in the same change*. The legal pages name the fields and
      why each is necessary; a source that quietly adds one makes them wrong.

- [ ] **Every ROLE the source lists is one the purpose needs — a register's whole list is
      not the scope.** Companies House lists the company secretary beside the directors, and
      the officers import took all of them. A secretary has no vote and no control, and the
      register states no birth date for one: a group's secretary came in once per subsidiary
      (James Oliver Earley, 13 Unilever companies, 13 persons) and the only way to join them
      was to store more about a person the graph's question does not need. They were
      dropped instead (2026-11-22, findings item 148). When records of a kind cannot be told
      apart with what the source gives, ask whether that kind is needed before asking for
      more data.

- [ ] **What is kept for one purpose goes when the purpose ends, in the statement that ends
      it.** A report keeps a hash of its sender's address, so that a second report of the same
      thing is told from the first. That is asked while the first is open or in review: the
      SET that closes a report clears the hash, and every way of closing one goes through that
      line (`_moved_to` in `app/routers/flags.py`). A retention written in a design note
      deletes nothing. Name the code that does, and the test that closes a report each way.

- [ ] **Before a text goes to somebody else, look at what it says of people beyond what you
      ask.** A company's announcement that a director leaves sometimes gives the reason. Of 713
      read on 2026-12-30 one names the person's health, which the GDPR protects apart (Art. 9),
      six name a death on the board. The question to the model is who leaves which post on which
      day, so the one is not sent (`departure_reader.tells_of_health`). Search the real texts for
      such words, count, and read where else they stand: "health" is in 80 of them, as a rule in
      an insurance benefit or a company's name.

## Public reads and deletion

- [ ] **A new public read goes through the suppression guard and into the walk.** The
      filter was written out per route, so ten routes had none: a suppressed person was
      served by `GET /persons/{id}`, drawn in a company's timeline, linked in the provenance
      list and exported in the spreadsheet's Claims sheet (findings item 130). Every read
      asks `suppressions.guard(session)` — `node(id)` for what it is about, `edge(...)` for
      every holding or seat it lists — and
      `tests/integration/test_suppression_reads_it.py` walks every GET route the app
      declares; a route it does not know fails it. A reader that takes rows straight from
      `Claim` or `StakeHistory` (they outlive a deleted edge) filters them the same way.

- [ ] **A property that holds a name in words goes into three places: the guard, the walk and
      the delete.** An id leads to the record it means; a name in a text does not. The SEC's
      statements name co-filers who are nobody's node, a filing group is called after who
      files, a footnote is quoted, a run is logged under what was typed. So every reader hands
      its finished answer to `Guard.clean`, which leaves out what names a suppressed record;
      `node_forget.delete_node` takes a deleted person's name out of the same texts; and the
      walk plants the name in each of them. Whether a text means somebody is one rule for both
      (`app/mentions.py`). Its two mistakes are not alike: a wrong yes leaves one entry out, a
      wrong no shows a name that should be gone, so it is wide. Tried with the 2,962 persons of
      a rebuild on the 4,641 names its filings and its run log state: 465 are the person's name
      word for word, 86 more are taken for theirs, most of them trusts called after them, and
      fewer than twenty are somebody else, a father or a son where one of the two texts states
      no "Jr.", or "William Richard Anderson" for Richard H. Anderson. A delete changes what is
      stored, so it also asks who else at the same company bears the name.

- [ ] **To find where a name is stored, read every row of every type, not the list of columns
      you have in mind.** The test of the complete deletion plants a person, deletes them and
      then searches each type of the schema for the name (`_saying` in
      `tests/integration/test_node_forget_it.py`). A property somebody adds next year is in it
      without being named.

- [ ] **A property kept for one internal use is made unreadable where nodes become
      responses, not at each route.** `Person.match_keys` holds what the dedupe tells
      namesakes apart by. Two dozen reads hand a whole node to the client
      (`dict(record["p"])`), and the first test of "no read serves it" found two that took
      their rows another way — the search's SQL rows and the timeline's parties (findings
      item 124, step 5). So it is dropped where a stored node becomes a dict
      (`database.PRIVATE_PROPERTIES`, `public_props`), read only by a query that names it,
      and a test walks every public GET route with the value planted. Before adding a
      private field, find every way a node leaves the database — and let a walk, not a
      list of routes you remembered, be the proof.

- [ ] **A public read whose answer grows with the company takes a turn.** Most answers are a few
      kilobytes. A company's page, its tree and its spreadsheet are put together from up to
      thousands of companies. Such a route has `dependencies=[LARGE_ANSWER]` (`app/turns.py`),
      so that a few are built at a time and the others wait. Measure a new read, its memory
      too, with the largest company there is (BlackRock's tree, Berkshire's holders) and with
      several callers, not with one. Two habits keep it small. Say what the route returns
      (`-> dict[str, Any]`), or FastAPI copies the answer value by value on the event loop: 0.7
      seconds for a tree of 5,000 companies, 0.05 with it. And write a document piece by piece
      instead of joining it first: BlackRock's spreadsheet needs 45 MB that way and needed 102.

- [ ] **A cleanup is scoped to what the action touched, and deletes by id.** The admin
      route that deleted a company matched it by name (every company of that name went) and
      then removed "the orphans": every person and company in the whole graph without an
      edge. On dev that was 75 records nobody asked about — the Wikidata claims-only
      endpoints, kept without edges on purpose, with 60 claims — and with a full GLEIF import
      most companies have no edge at all. Nobody called it; it was removed (findings item
      127). "Has no edge" is not "is rubbish": a node can be held by its claims alone.

- [ ] **A log line is a copy with a life of its own.** What the app prints is kept by whoever
      runs it, under their rules. So the app writes its own line for a request, `GET
      /entities/{entity_id} 200 12 ms`: the route's template, the status and the time, nothing
      of who asked for what (`_note_request` in `app/main.py`), and the server's standard line
      is off. A test starts a real server and reads what it prints
      (`tests/test_request_log.py`); asking the app in-process would not show the server's own.

- [ ] **A new row type that names a node by id is added to the delete's list.** `DETACH
      DELETE` takes a node and its edges; claims, stake history, industry codes, the merge
      log (both names in plain text), flags, pins, forwarding rows and the stored image name
      it by id and stayed — a deleted person was still described row by row (findings item
      129). `app.node_forget.ROWS` is the list, next to `merged_ids.REFERENCE_COLUMNS` (what a
      merge re-points); a type with a `*_id` column pointing at a Person or an Entity goes
      into the one it belongs to, with an indexed column, and the integration test's own
      column list (written out, not read from the module — a test that takes its columns
      from the code it checks let three mutants live).
