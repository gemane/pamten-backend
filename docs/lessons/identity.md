# Lessons: Identity, ids and merging

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

This is where a new source does the most damage, because a wrong merge is much harder to
undo than a missing one. See [`deduplication.md`](../deduplication.md) for the model.

- [Hard identifiers](#hard-identifiers)
- [Registers and knowledge bases](#registers-and-knowledge-bases)
- [Finding the node](#finding-the-node)
- [When only a name proposes a pair](#when-only-a-name-proposes-a-pair)
- [People](#people)
- [Merging and writing](#merging-and-writing)

## Hard identifiers

- [ ] **Identifiers first** — LEI, CIK, Companies House number, Wikidata QID. These are
      what make the record findable and mergeable later; a company with a name and nothing
      else is a duplicate waiting to happen.

- [ ] **Match on a hard identifier when the source has one.** Shared LEI/CIK/CH number is
      proof; a shared name is a hint.

- [ ] **A hard id is one party, of one vertex type.** Give an id only to the name it was
      stated for: a filing's own CIK on another co-filer's name made Buffett a Person
      carrying Berkshire's CIK. Decide human or company before touching the name (Form 4
      "EMBRAER S.A." turned around as 'LAST FIRST' lost its suffix and became a Person),
      treat a code that allows both (13D/G `HC`) as unknown rather than as a company, and
      when a CIK already sits on a Person never mint an Entity with it, or the reverse —
      `sec:0001228922` was both (findings item 21, 2026-10-31). **And a type code the filer
      ticks is a statement, not a fact:** two filings of one man, six days apart, gave two
      codes, and he was both again (findings item 341). Where the source keeps a record of its
      own — EDGAR writes a person surname first — let it speak before the box does, and have a
      check look for one id on two vertex types: nothing else shows it. **And a register's record
      often tells the kind by what it leaves empty:** a director called de Sa and six trustees
      who file in their own names stood as companies, and no word list tells "Doe Jane" from
      "Eversource Energy". EDGAR's record does: a person gives a mailing address and nothing a
      company registers with (findings items 368, 381). Count such a sign over both kinds first
      — 385 of 400 people have it, and of 3,216 companies only those that were people — and
      take it as proof one way only. **And an id can change
      hands:** Warren Buffett's estate files under his CIK. "One id, one party" then needs a
      day — the register's own record of when the name on the id changed — on every path that
      reads by the id: whose statement this is, whose former name, whose past holdings. Measure
      which case is the rule before writing one: 204 of 211 estates have a number of their own,
      so "an estate gets no CIK" would have taken a good id from nearly all of them.

- [ ] **Node ids are slug-safe: no slashes, ever.** Ids travel as URL path parameters and
      the ASGI server percent-decodes the path *before* routing, so an id containing `/`
      makes its page unreachable. Never embed an API self-link verbatim; mint
      `prefix:{part}:{part}` from its stable components (the `chpsc:` ids did it wrong,
      shipped, and needed a routing workaround plus a data migration). **And key the id
      on the source's hard id when the writer has one** (`app.node_ids.mint_node_id`:
      `lei:`, `sec:{cik}`, `wd:Q…`, your register's own prefix): a uuid is re-minted by
      every rebuild, and every shared link, pin and flag that named the node broke with
      it — 2,225 dev nodes carried a QID or a CIK under a uuid until 2026-10-26. A
      name-only node keeps a uuid; a malformed value is never keyed on. **A writer that
      stamps a hard id onto an existing node re-keys it** (`node_ids.key_on_learning`, the
      return value is the id from then on): an Exhibit 21 row or a 13D party created by
      name and later met with its CIK kept its uuid once the one-off heal was removed
      (2 after the 2026-10-27 rebuild). A new stamping site calls it too — **a keyed node
      included**: a `sec:` node that takes an LEI must become `lei:`, or the GLEIF delta,
      which addresses `lei:` ids, never sees it again (findings item 20, 2026-10-30). The
      id must not depend on which source writes first. A helper that re-keys the node you
      hold (a GLEIF join) leaves you its old id: follow the forwarding row
      (`merged_ids.resolve_current_id`) before the next write (findings item 22, 2026-10-31).

- [ ] **A checksum says a value is well formed, not that it is a value.** The placeholder
      a filer types for "none" can pass it: nine zeros are a CUSIP with a right check digit,
      nine of 4,871 covers state them, and four unrelated companies shared that "security"
      (findings item 227). Look at the most frequent values a new field takes before
      trusting its validator — and refuse exactly what was seen: real CUSIPs begin with
      zeros, so only the code of zeros alone went out.

- [ ] **A value typed by a third party is kept with who typed it, and "first read wins" is
      named as what it is: the order of reading.** A 13D/G cover's CUSIP is typed by the
      holder; the issuer's node took the first one read, and one filer's typo gave Orion
      Group Holdings another company's security (findings item 178). Keep the value on the
      statement's own edge, so the node can be judged against all of them. And measure a
      replacement rule against what consumes the value before choosing it: against GLEIF's
      mapping file "most holders" gained 18 links and lost 7, "the newest statement" kept
      the typo, and the rule that went in changes a node only on evidence that its code is
      another company's — one node of 1,213.

- [ ] **When the source NAMES the register, use the name before any guess.**
      `register_for_name` matches the filer's words against every name GLEIF lists for the
      country's registers (local names, organisation names, sites) — it keys funds and
      German companies, which no country rule can. Measure a source's phrasings before
      adding aliases: `manage.py audit-psc-registers` is the model — coverage per rule and
      the unkeyed phrasings per country, each alias line citing its count.

- [ ] **A stated register is a hard identifier — mint it through `gleif_reference`.**
      `make_register_id(code, number)` (placeholder RAs excluded, zero-normalization for
      the audited US registers where sources demonstrably disagree on padding);
      `sole_register_for_country` for country-only statements; `register_for_place` for
      sub-national ones — **audited countries only**: the raw exactly-one rule would have
      stamped Bavarian HRB numbers onto a Foundations Directory; `register_for_number_format`
      where the NUMBER's format names the register (Japan lists four registers, but a
      dashed `0104-01-056795` is a Legal Affairs Bureau company registration number and
      nothing else — SoftBank Group's PSC record stayed a name-only twin of its LEI node
      without it); `general_register_for_country` for the 67 countries where the GLEIF
      audit (`manage.py audit-registers`, `data/general_registers.json`) shows one
      register holding ≥ 90% of the country's companies — re-run the audit, never add a
      country by hand. Mint through `make_register_id` and nothing else: it folds the
      registers GLEIF keys one national number under (Swiss UID, French SIREN) and fixes
      one spelling, so keys agree wherever they are minted. A new source that writes a
      register's numbers another way (case, a country or register prefix, separators)
      gets a style in `_NUMBER_STYLES` that rewrites only the shape it recognises —
      measure it on the golden copy first: no two live LEIs may come to share a key
      (Gibraltar's `00012`/`012` did). And read *every* field the
      source might put the register in: real filings had it in `legal_authority` with
      `place_registered: "N/A"`.
      A number in the register's field is not always the register's: US filers give
      their EIN (`NN-NNNNNNN`) beside the register they name — 933 corporate PSCs
      (findings item 25). Check the number's shape against the register before keying.

- [ ] **Registers move; don't fight history.** A current-key mismatch is not evidence of a
      different company — Tesla's Delaware pair lives in `former_register_ids` now, the
      dedup matches held-vs-holds, and a refresh that sees a registration change must
      preserve the outgoing pair (see `import_lei_cdf_delta`), not overwrite it.

- [ ] **An identifier can name a predecessor.** A security, a ticker or a CIK outlives the
      company it was issued to: Sirius XM's old CUSIP maps (GLEIF's LEI-ISIN file) to the old
      Sirius, now SIRIUS XM INC. — the subsidiary the filer's own Exhibit 21 lists. The bridge
      joined parent and subsidiary, and the merge turned the filer's edge into a self-loop
      (findings item 94). Before a join on any shared id, check that neither node owns the
      other; a company does not own itself.
      It is not the age of the identifier: Sirius XM's is its NEWEST security (covers of
      2024–2026), and the record it maps to was the listed company until it was renamed
      to the subsidiary; Core Scientific's is an old one. What both records share is that
      their CURRENT name is no name the registrant has or had — only their previous name
      is. Where the other node is not on the graph there is no edge to ask, so ask the
      two registers for their names and compare them whole: "Holdings" is the difference
      (findings item 228).
      The same check picks among several: evidence gathered from many filers carries one
      filer's typo sooner or later, and "more than one answer → none" then loses a link that
      was right. One holder typed Rekor Systems' CUSIP on a statement about Kartoon Studios;
      two LEIs, an umbrella, the LEI gone — the rebuild after item 296 wrote that older
      statement. Ask each candidate the question the winner has to pass anyway (does the
      record bear the registrant's name?) and take the one that does, when it is one
      (findings item 299).

- [ ] **Compare ids in their normal form on both sides.** The guard compared the
      write's padded CIK with a node's bare one and read the same filer as another
      (caught by `test_sec_former_names_it`, not by the new tests). Normalise the stored
      value too (`normalize_cik`, upper-case LEIs) wherever an id decides.

## Registers and knowledge bases

- [ ] **Registers write the node, knowledge bases enrich it — so registers run first, and
      the item found for a company lands on that company's node.** The sources ran in
      registration order, Wikidata before SEC EDGAR: Shentel's item states no register id,
      so the run wrote wd:Q23073960 named by the label, and the SEC wrote the filer
      SHENANDOAH TELECOMMUNICATIONS CO/VA/ five seconds later beside it — the legal name sat
      only in the item's aliases, which no writer reads (findings item 60, 2026-11-05).
      `registered()` now orders the sources by the catalogue's quality band, and the Wikidata
      scrape hands the node the query resolved to into the searched item's write (`anchor`):
      an item with no register id enriches it when it bears one of the node's names with the
      legal form kept. Order is a declared property of the registry, never a hope.

- [ ] **A knowledge base writes no address and no type.** Wikidata writes no `country`,
      `countries`, `hq_*`, `hq_locations` or `type`, neither on create nor on update
      (2026-10-27): the registers state them, and an item often describes a group, not
      the legal entity. Unilever's Q157062 states the United Kingdom and the Netherlands
      in arbitrary order; the Wikidata update wrote NL over the GB that GLEIF and
      Companies House state for UNILEVER PLC. A crowd-edited source enriches with what
      no register states (description, employees, revenue, logo, website) and never
      outranks a register on a fact the register owns.

- [ ] **A knowledge base writes no hard id either — its ids are a pointer.** Wikidata's
      LEI and CIK find the register node and, where the graph lacks the company, the
      register writes it (`app.scraper.register_pointer`: GLEIF's API, EDGAR's
      submissions). An item is an organisation, not a legal entity: BlackRock's still
      states the pre-2024 parent's CIK, the writer stamped it on the listed BlackRock
      (2026-10-28 rebuild), and the SEC name for that CIK renamed it "BlackRock Finance,
      Inc." while its own filings drew a second node. A node whose register id the
      source's ids contradict gets nothing from that source; test against **every** id
      the source states (Google's item has two CIKs, Barclays' and Unilever's two LEIs).
      And when a source states several ids of one register, decide which the node is by
      the register's own word, never by the list's order: an item for a group is its top
      legal entity — Barclays' two LEIs at equal rank put the item on the Bank, a
      subsidiary, until the parent per GLEIF came first (findings item 61, 2026-11-06).
      And apply that order wherever the ids are asked — the lookup that finds the node
      as much as the pointer that writes one. The pointer learnt the order and the item
      still landed on the Bank in the next rebuild: both LEI nodes existed, and the lookup
      found the first-listed one before any pointer ran (2026-11-06). But do not reorder
      the REGISTERS on a principle without a guard over every item: "an LEI before a CIK"
      reads well, yet on dev two of the four items whose LEI and CIK name different nodes
      state a subsidiary's LEI beside the parent's CIK (Chevron U.S.A. Inc., WesBanco
      Bank) — the lookup kept the CIK first (findings items 61 and 66, guard 2026-11-06).
      And a related item (a subsidiary, an owner, a successor) that finds an existing node
      must still go through the writer when that node lacks the item: "the node exists, draw
      the edge" was right only while the knowledge base wrote its nodes itself; once the
      registers wrote them first, MUFG's filer took Morgan Stanley's owner edge and kept
      neither the item nor the LEI it states (`_resolve_related_company`, findings item 66).

- [ ] **A knowledge base's node without a pointer must not outrank the register's node of the
      same name.** Wikidata's Grupo Bimbo (Q775031) states no LEI, so it made its own `wd:` node
      with no holdings, and only its name equalled the query: "Grupo Bimbo" opened it instead of
      GLEIF's GRUPO BIMBO S A B DE C V with 45 subsidiaries. Compare names without the register's
      own legal form (its ELF code's abbreviations), and move the register's node up, not the twin
      down — moving the twin let a subsidiary in between rise (findings item 75, 2026-11-07).

- [ ] **Where a knowledge base and a register disagree, report it — to us and to them.**
      `manage.py wikidata-suggestions` compares each item's LEI/CIK with the node's register
      ids and writes a CSV plus a QuickStatements batch for a person to submit (never an
      automatic edit). A suggested addition is confident only when the register agrees with
      the item on more than the name (country, or another id the item already states): the
      graph may have met the item by name alone. The first run (2026-10-29) also caught our
      own errors — Tencent's node carried Tencent Music's CIK, Baillie Gifford & Co the CIK of
      Baillie Gifford Funds — so read the `review` rows as findings about the graph too. Only
      CC0-compatible registers feed it (GLEIF, EDGAR); Companies House's OGL is a lawyer question.
      **A refusal leaves no trace to report from:** the scraper writes nothing of an item it
      refuses, not even the id, so a report reading only the nodes that carry an item id lost
      BlackRock after the 2026-10-29 rebuild. Find refused items from the register side — the
      items that state the ids of the nodes without one (`items_stating`, WDQS) — and judge
      each pair with the same contradiction rule the writer uses.

- [ ] **A reader by id must run after the source that writes the id — or once more.**
      The sources ran in registration order, Wikidata before SEC EDGAR, so on a company's
      first scrape the SEC wrote the CIK only after Wikidata had searched by name: Toast,
      Inc. stayed without its item in rebuild 10-31b although the item states that CIK
      (findings item 27; the registers run first since item 60, which settles the common
      case, not a register that is off). A source that finds its match by a stored id declares
      `reads_stored_ids=True`. Both dispatchers (`run_scrape_all` and the on-demand
      `_run_instant_sources`) then repeat a run that found nothing, once, when the node
      gained an id during the scrape (`runner_sec.rerun_for_new_ids`; the run log says
      `new_ids`). Unchanged ids mean no second ask. The same for a reader of the graph's
      PEOPLE: the SEC's seat-holders pass looks up the Form 4s and departures of everyone
      with an open seat, and the knowledge base that writes the officers now runs after it
      — 22 persons kept their CIK and lost their item id, five lost their Form 4 holding,
      and Alphabet's run-all total fell 41 → 38 in the 2026-11-06 rebuild. Both dispatchers
      run that pass once more when the filer gained seat holders without a holding
      (`runner_sec.seat_rerun_target`; the run log says `new_seats`; findings item 67). An
      "open seat" is not "a person to ask": a founder's role never ends, so a lookup keyed on
      open seats met the dead — harmless while their names found nobody, a stale stake the day
      a better name lookup resolved one (Steve Jobs' Form 4 of 2007, findings item 149). When
      a lookup gets better, re-read who it is asked for. A
      backfill that "only fills blanks" must fill the item id too — the person writer
      filled aliases and never `wikidata_id` for a person the SEC had written first.
      And a step after the run that reads a source's `entity_id` reads it under the id
      the node has NOW: a later source in the same run can re-key it (Wikidata states
      the LEI, `node_ids` renames `sec:{CIK}` to `lei:{LEI}`, a `MergedId` row
      forwards). The rerun read BofA's, NYT's, Wells Fargo's and Morgan Stanley's seats
      under the old `sec:` id, found no node and asked nothing — five persons kept no
      Form 4 holding in two rebuilds (2026-11-07b; findings item 67 b,
      `runner_sec.seat_rerun_target`).

## Finding the node

- [ ] **Read by the id the database already holds before searching by name.** A per-company
      reader resolves the query to its node first and, when the node carries the source's id,
      fetches by that id; the name search is the fallback. The SEC scrape searched by name
      only and missed SpaceX (a trade name) and Nestlé (no 10-K/20-F) although both nodes held
      the right CIK (2026-10-27); Exhibit 21, acquisitions and 13F already read by the number.
      A knowledge base too: the Wikidata scrape searched labels with EDGAR's spelling
      ("Trade Desk, Inc.", "Wells Fargo & Company/Mn") and answered `no_results` for 14
      companies whose item states the node's CIK; it now reads the node's QID, then the
      item stating its CIK, then its LEI (findings item 7, 2026-10-31). An id-found record
      still passes the kind check — GitLab's CIK sits on the software item. A name without
      its legal form is asked only after that, and held to a name's standard: the record's
      own label reduces to the same words, two or more, one candidate ("Inter & Co" → "inter"
      → Inter Milan).
      And the weaker search is for an id that names NOTHING, never for one that could not be
      asked: "too busy" on TSMC's CIK was caught as "the lookup only saves a search", the name
      found another item of that name (Q131633633 for Q713418), the node took it, its chairman
      and founder went — and the scrape said "ok", so no retry ran. 30 lookups in 14 of 51
      rebuilds fell through this way. A failed request on the strong path fails the step, as
      it does on the weak one (findings item 302).

- [ ] **A name search must find every registrant of the name, whatever it files — and read
      every shape the index answers in.** A lookup filtered to the forms the issuers file
      (10-K, 20-F) never finds a filer that only holds: Tesla's seven 13D/G holders were in
      the target list for their own holdings and had a CIK only because Tesla's scrape had
      written them first; the night Tesla's 13D/G page was lost to the network they scraped
      nothing (93 edges, 56 issuer nodes). The same lookup read only EDGAR's list answer,
      so a name with exactly one registrant (Sears Holdings Corp) came back as its filing
      feed and was "not found", while the person lookup beside it read both shapes. An
      unfiltered index lists holdings, subsidiaries, ADR programmes and namesakes beside the
      company, so it is held to an exact name, never a similarity (findings item 63,
      2026-11-06). Probe a new index with a lone match, a list, and a name the source holds
      twice before trusting its parser. And know what the index matches ON: browse-edgar
      matches a PREFIX of the registered spelling, so "Independent Franchise Partners, Llp"
      lists nothing and "independent franchise partners" lists the filer — the exact key
      folds the form, the index does not. Ask it once more with the name's base words when
      the full name lists no registrant of the key, hold the answer to the same key — and to
      a registrant that files what you read: the broader query lists a dormant duplicate
      alone when the filer is spelled otherwise ("t rowe price group" → T ROWE PRICE GROUP
      INC, no-action letters, never PRICE T ROWE GROUP INC), and a lone answer skips the
      duplicate ranking. A record with nothing to read (YouTube Inc, REGDEX 2006) is no
      find (findings item 69, 2026-11-06).

- [ ] **A name that reaches its company only through what another scrape wrote is not
      resolved — run every target through the bare lookup.** "Oppenheimer Funds Inc" was a
      scrape target for six rebuilds and never met the name search: two issuers' scrapes
      wrote the holder's node first, under the spelling of its 2015 statement, and the
      target matched that node. A better reading of the cover then took the 2016 statement,
      which spells the filer "OppenheimerFunds, Inc." — and the target fell to the lookup,
      which dropped the real filer (the spelling is its FORMER name, and a list hit is held
      against the current one) and took a registrant of 2003 that carries the name today:
      26 holdings became 1. A register's list of former names is the register's own word
      that two names are one filer: when the holder of the name today files nothing you
      read, ask the list for the one that bore it and does (findings item 285, 2026-12-17)
      — unless today's holder has filed since the rename: the guard over 1,325 names showed
      Wellington Management Co LLP, a living registrant, handed to the Group that bore its
      name until 2014. A rule about a "dormant" record says what dormant means, in dates.
      The check that finds the others: each target's stored id against a fresh lookup of
      its name — ten more differed (item 287): three were renamed and nobody bears the old
      name today, so the hold against the current name refused the only registrant the
      list gave. A rule written for the case "the holder of the name today is dormant"
      missed the case "nobody holds it" — when you add a rule for one shape of a register
      record, list the neighbouring shapes and test each (item 287, 2026-12-18: 47 of 1,333
      names changed, all to the CIK dev held for them already).

- [ ] **A lookup by name answers with the company the name names, or with nothing.** A
      query written with its legal form is a whole legal name: a node whose name holds a word
      more, or ends in another form, is another company — however many of the query's words
      it carries. "Citadel Securities Llc" took Citadel Securities GP LLC while the LLC's own
      node was not there yet, and the scrape read the GP's CIK (findings item 104,
      2026-11-11). Test a resolver change with each target's own node hidden: that is the
      moment a loose rule hands over a neighbour (35 subsidiaries and siblings on dev).

- [ ] **A contradiction means "not this node" — say how the node was found before refusing.**
      A node the item's own ids found and whose register id disagrees is a refusal. A node
      found by the name alone is only one company of that name: J.P. Morgan Securities LLC
      and PLC both key "jp morgan securities", the first item's LEI wrote its GLEIF node,
      the second item found that node by name, its LEI disagreed, and nothing was written —
      which of the two existed depended on the order of the subsidiary list (findings
      item 30, 2026-11-01). Set the name hit aside and let the item's ids go to their
      register (and keep the refusal when none knows them — no twin of the name); the name checks on what the register writes (`register_pointer.stale`)
      still refuse an item whose ids are an old parent's (BlackRock).

- [ ] **A stated id can be somebody else's, and one sign alone does not show it.** Vale's
      item describes the Brazilian miner and states the LEI of VALE in France (findings item
      429). "The item's country is not the register's" would have doubted 13 of dev's 244
      items to find that one: the other twelve are groups with a holding abroad. What tells
      is a company of the item's FULL name at home, beside the LEI's company abroad. And a
      decision against a source's word is met again at every later reading: the first
      version put the item right, and the second scrape refused it, because the LEI still
      contradicted the company. Run a rule about identity twice, and in each order the
      nodes can arrive in (the company first, the relation first, both there already).
- [ ] **A query to an outside service is not tested until the service has answered it.** The
      question for that evidence passed its test on a made-up answer; Wikidata's query
      service answered HTTP 500 to it (a branch of nothing but "label or alias" is a shape
      it does not take). Send each new question once, and give it a daily one in
      `app/source_contracts.py`.

- [ ] **A name hit that holds another register id is unconfirmed, not agreed — ask the
      register before writing onto it.** "No contradiction" is not "the same company": an
      item that states only an LEI cannot contradict a filer that holds only a CIK. Liberty
      Media's item (the Nevada company's LEI) took the Delaware filer of the same name that a
      Berkshire 13G had written first, and GLEIF, asked afterwards, refused the join and wrote
      its own node without the item (findings item 50, 2026-11-04). Ask the item's register
      first, with the name's node as its candidate, and let its answer pick the node — then
      the order of the writes no longer decides.

- [ ] **A lookup by name answers with several companies — `LIMIT 1` without an order is a
      draw.** The key of a name has dropped the legal form, so "VIAVI Solutions" is an Inc.,
      an LLC and a GmbH, and "América Móvil" was a Dutch subsidiary alone, because the key
      does not know "SAB de CV": the Mexican group's logo, website and founder stood there
      (findings items 430 and 475). Read all of them, say what puts one before the other (the
      full name, the country, a register's word), and let a name without its form count only
      at home. When two are left that nothing tells apart, take neither. Then measure on every
      record you have, by the name alone: the rule that was "right by luck" shows there, and
      so does what the new one loses (a group registered abroad: iQIYI, Fendi).

- [ ] **A name match cannot tell a group from its member; the graph can.** "America Movil"
      opened América Móvil B.V. (its legal form stripped, the name equalled the query) above
      AMERICA MOVIL SAB DE CV, which owns it; "Gazprom" opened Gazprom Neft above PJSC Gazprom,
      whose register names are Cyrillic but for one with the legal form in front; "Investor AB"
      a holding subsidiary, because GLEIF spells "Aktiebolag" out. A candidate that owns another
      candidate as a subsidiary (RR, Exhibit 21, a majority — never a stake) and matches the
      query goes first — but a subsidiary that bears the query's own name keeps its place, or
      "Heineken International" and "T. Rowe Price Associates" open the group they belong to
      (guard of all 214 targets, 2026-11-08; findings item 76).

- [ ] **A record without a hard id is joined by what it states, all of it.** A foreign owner
      in another register's file (a corporate PSC) gives its name with the legal form, a
      place and an address: when they all agree with the register's record, it is that
      record (`psc_same_legal_entity`, findings item 25). Keep the stated place when you
      import — it was dropped, and with it the only evidence besides the name.

- [ ] **A link the registers already state between the pair is evidence too.** The
      PSC/GLEIF join (#505) needed the PSC's address to be GLEIF's building, so it refused
      Hitachi (the filer wrote English, GLEIF holds Japanese) and Citigroup (a New York
      office against a Delaware agent) — yet GLEIF itself names that record as the parent
      of the UK company the PSC owns. Where the two registers' edges meet on one node, a
      GLEIF OWNS edge from the candidate stands in for the address, never for the name,
      the place or the date. It also decides between same-name records: the one GLEIF
      names beats a branch (BNP Paribas, ICBC's head office), and if GLEIF names a
      same-name record that does not agree, none joins (#507, 2026-10-31: +488 joins,
      3 redirected, 10 refused on the full snapshot).

- [ ] **Compare a building as a building, against every address the register gives.**
      Two registers write one building differently: a suite one omits ("1314 DOUGLAS
      STREET, SUITE 1400" / "1314 DOUGLAS STREET"), "Northwest" for "NW", a building's name
      in front, a headquarters in Japanese script beside a Latin registered address. Compare
      house number, street word and city (`legal_identity._same_premises`), and try each
      address, not the first one present: SoftBank Group, National Indemnity and Lennar stayed
      two nodes each on an exact street-line match against the headquarters alone (findings
      item 31, 2026-11-01). Read a compound number whole — "1-7-1 Kaigan" is not "3-5-1
      Kaigan". An address is supporting evidence only; a parent and its subsidiary share one
      (Domino's), so the name and legal form decide first.

## When only a name proposes a pair

- [ ] **When only a name proposes a pair, let the source's own documents settle it — and
      read them.** An LEI-only node and a CIK-only filer of one name share no hard id; the
      filer's own filings stating the LEI do (`sec_lei`, 2026-10-27). A search hit says only
      that the code occurs in some document of that filer. A guarantor's prospectus carries
      the issuer's LEI, and one document can be filed under two CIKs. So validate the
      identifier's checksum, take a lone LEI only from a document the filer filed alone,
      and otherwise require the name to label the code. A miss is "unknown", never "different".
      And ask the documents in EVERY path that joins the pair: the dedup bridge asked them
      first, the Wikidata pointer's stated-CIK attach asked the registers only, and a GLEIF
      record with a P.O. box EDGAR omits was "weak" there while the filer's N-PX stated the
      LEI (Capital Ventures International, findings item 63, 2026-11-06).
      The third place was the SEC writer's own name match (`graph_writer._not_this_filer`): it asked the registers
      only, refused the same record, minted a `sec:` twin and left the bridge to merge it twelve
      seconds later — a merge and a re-key in every rebuild until it asked the filing first too
      (findings item 64, 2026-11-06). Three deciders, one order: filing, then registers.
      And when neither register names the other's id, look for a THIRD party whose job is
      the link: an issuer's national numbering agency reports each security's issuer LEI
      (ANNA, published daily by GLEIF as the LEI-ISIN file), and EDGAR states the issuer's
      CUSIP — a US ISIN is the CUSIP plus a check digit. Sirius XM's GLEIF record was renamed
      in 2024 and EDGAR caught up in 2026, so the registers' names disagreed on the reference
      day; its CUSIP's ISIN names the LEI. Hold such a link to ONE answer: a fund family's
      CUSIPs map to each fund's LEI, so a node whose securities name several issuers is an
      umbrella and none of them (findings item 71, 2026-11-07).
      Run such a bridge where its input exists: the CUSIPs arrive with the scrapes (13F,
      13D/G covers), not with a bulk import, so the bridge runs after the daily GLEIF
      delta and the rebuild's replay (the `nightly` and `after-scrapes` profiles of
      `app/finishing.py`), never in the `import` profile — there it would
      download 33 MB to find nothing (findings item 71, 2026-11-07).

- [ ] **A register's record of an entity that ceased is not the registrant that files today.**
      A company can be replaced by a new legal entity that keeps its public ids: a US
      holding-company reorganisation makes a new corporation the *successor issuer* under
      Rule 12g-3(a), and it keeps the CIK while the old corporation is dissolved; GLEIF
      retires the old LEI and issues a new one, and states no link between them; the
      knowledge base keeps pointing at the old (ONEOK, 2026-09-10, findings item 84). A join
      that compares names and addresses at the record's last day finds them equal, because
      they ARE equal — the successor has the same name, the same building and the same
      register. What differs is time: the record says the entity ceased by day `D`, and the
      filer filed after `D`; a dead entity files nothing. Make the register's own end status
      (GLEIF RETIRED / MERGED, EntityStatus INACTIVE) a veto against any filer with a later
      filing, and keep joining a filer whose last filing lies before the end — that filer
      ended with the entity (Viacom Inc., Form 15 of 2019). Test the pair that must still
      join beside the one that must not.

- [ ] **When no document settles it, ask the registers — at the record's own date.** Two
      registers describe one legal entity when the legal name (form kept), the place of
      registration and, for a weak record, the address or a subsidiary agree — compared on
      the day the record was last true, not today: a lapsed LEI's data is a snapshot
      (NYT's of 2021). A parent link in force vetoes (Domino's LLC under the Inc.). Run the
      rule in every writer where the pair can meet, or the write order decides
      (`legal_identity`, 2026-10-30).

- [ ] **A similarity score cannot tell a sponsor from its vehicle.** "Baillie Gifford & Co"
      and "BAILLIE GIFFORD FUNDS" score 0.84, and the manager took the funds' CIK. When the
      extra words in a candidate's name make it another kind of entity (a fund, a trust, a
      finance subsidiary), reject it on the words, not on a higher threshold — a threshold
      high enough to drop "Funds" also drops "Goldman Sachs" → "GOLDMAN SACHS GROUP".

- [ ] **Test what a signal means when it DISAGREES before using it as a veto.** Two register
      entries with different identity-verification days looked like two people. Among
      names only one person bears the days differ in 4 % of the groups — one person,
      verified again by an agent. As a veto it would have held back one true merge in
      twenty-five; as evidence when it AGREES it is wrong in 0.002 % (item 124, step 5).

- [ ] **Measure a matching rule at the size it will run at, and ask what a piece of
      evidence is evidence ABOUT.** "Same name and birth month" was measured on dev's 6,102
      officers: 231 pairs, 0.05 expected wrong. On the full UK register (14 million people)
      the same rule joins at least 25,000 pairs of different people, because a common name
      has hundreds of bearers and only about 605 birth months to put them in — one group in
      six for the names a scrape starts from (findings item 124). Two lessons: the strength
      of a coincidence depends on how many candidates there are, so count them (here: the
      birth months a name spans) inside the rule; and evidence found between two members of
      a group — one shared company — says nothing about the others, so join pair by pair.
      And check the yardstick before trusting it: the register's identity-verification day
      looked like proof of two people when it differed, and differs in 4 % of the groups of
      a name only one person bears.

- [ ] **Match a record to what is stored by everything that identifies it — a period as
      well as a person and a role.** The officers import ended "the seat this source holds
      open for that person in that role" when the register showed a resignation. A person
      who resigned and was appointed again has two records, so the SECOND run matched the
      old resignation to the new seat and wrote the earlier term as a closed seat — the
      first run had written nothing of it, and the two runs disagreed (20 seats on dev,
      findings item 121). And the reverse trap sits next to it: an end that touches the
      open seat's start (resigned and re-appointed the same day) would have closed a seat
      its holder serves in. Ask of every "end it" rule: which term is this the end of, and
      does the holder appear as serving in the very same answer?

## People

- [ ] **A rule about who is the same person is asked at every door, or the first door
      decides.** "Something besides the name must agree" was written for the duplicate check
      in July 2026 and sharpened there ever since. The writers were older, ran before it, and
      took any person of exactly the name: Wikidata's with nothing to stop it, the
      SEC's unless the CIK differed. The check then met one entry and had nothing to judge —
      no line in the merge log, no undo — and whether Nelson Peltz was one entry or two hung
      on the order in which a rebuild wrote Wendy's filing group and Unilever's board. It
      looked right on dev, where names hardly collide; in the full UK register one SEC filer
      in nine has a namesake. The user had to ask why the rule was not used here (findings
      item 276). So: when a fix sharpens a decision, list every place that takes the same
      decision, and give them one function; a name-based lookup belongs in none of them
      (`tests/test_same_person.py` reads the source for it). And let the place that can log
      and undo do the joining: a writer that joins leaves neither trace nor way back.
- [ ] **Before a rule is applied everywhere, count what it would undo.** The check left two
      entries of letter for letter the same name to a human, against father and son. Taken
      over unchanged, 31 people the writers had joined — Elon Musk, Sergey Brin — would have
      stood twice after every rebuild. The signs that tell father and son apart (a mark, a
      number, a birth date, a death before the other's filing, one statement naming both) do
      the guarding now, and the pair without any is joined (findings item 276).
- [ ] **A doubt needs a way out that is a fact, or it doubles whoever it was not made for.**
      "One name carries a Jr., the other none" keeps a father and his son apart. Wikidata's
      list of every name a person ever had raises it for people without any namesake: once
      the writers no longer joined them by the name, Reed Hastings stood twice on Anthropic's
      board (findings item 365). The rule was right and stayed. What it lacked was the fact
      that answers it — both sources name one seat, from one time on, and nobody else of the
      name sits in it. So for every rule that hands a pair to a human, ask which stated fact
      would settle it, and count on real data how often the sources state it.
- [ ] **A lookup made narrower loses what it had found by luck — list those before it ships.**
      Until item 276 a row of an ownership table took the only bearer of the name in the
      graph, which the UK register makes a stranger. The tie that replaced it was a seat, a
      holding or a group that holds the issuer, and Tempus AI lost the holder of all its
      Class B shares: Eric Lefkofsky was known as its fellow party on Personalis alone
      (findings item 367). The duplicate check had counted fellow parties all along. So run
      the old and the new lookup over every row that found somebody, read each one the new
      one loses, and compare its idea of a tie with the other places that have one.
- [ ] **A new register of people brings namesakes no existing fact can join — say where
      they wait.** Companies House officers (2026-11-24) carry a birth month and no SEC
      number, EDGAR insiders the reverse: the same director at a listed company and at the
      group's UK subsidiary became two persons with nothing but the name between them
      (findings item 231: four pairs on dev). Before the source ships, scan for the pairs
      it creates against each existing source, and decide what they are: merged on a fact
      both sources state, or — as here — raised on the review list by a hint
      (`person_evidence.SAME_GROUP`) that merges nobody.
- [ ] **Parties a document names without an identifier are its words about a fact, not
      nodes — count them before drawing them.** A joint 13G names a fund family or a
      parent with its subsidiaries beside the filer of record, and the graph showed the
      filer alone (findings item 241). Drawing them as a joint 13D's group is drawn looked
      like the consistent fix. Measured on dev first: 1,298 of 3,728 open 13Gs are joint,
      not one of their 3,813 blocks carries a CIK, about 480 are natural persons, and one
      manager (FMR) would have hung off 147 group nodes. So the names went ON the holding
      (`co_filers`), written and cleared with the statement it cites. A party becomes a
      node when the source gives it an identifier or a second fact to match on; until
      then it is text, shown where the fact is shown.

- [ ] **When a record is found by its name, look at what else it says before you drop it — and
      ask the register before you believe it.** An older 13D found its party among the group's
      members by the name, and the CIK printed beside the name went nowhere, because the lookup
      had been built to answer "who is it", not "what do we learn": eleven people on dev stood
      without the number their own statement gives (findings item 276). Taking every such number
      would have been as wrong: of 21 stated on dev nine were another party's or nobody's,
      copied down a cover page by a filing agent. One request to EDGAR's record of the number
      tells them apart, name against name.

## Merging and writing

- [ ] **Use the existing writers** — `_upsert_entity_by_name`, `_upsert_person_by_name`. They
      already implement match-by-id-then-name-then-normalised, and the credibility rule that
      stops a weak source renaming a company. `resolve_entity_id` finds a company by its ids
      alone.

- [ ] **A thing that is not a legal person is not an Entity — give it its own vertex
      type.** A 13D filing group spent a year as an Entity of type `voting_group`, and
      every query that assumes an entity is a company had to fence it off: eight did
      (`not_a_voting_group`), the rest forgot — the 38 groups were the only entities
      without a nominee flag, were counted in the entity totals, and were offered to
      every heal that walks the entities. Since 2026-10-26 it is a `VotingGroup` with a
      `MEMBER_OF` edge, and nothing that walks the entities meets one. For a new kind
      of node (an agreement, a trust arrangement, a fund share class): a vertex type in
      `schema._INDEXES`, its name in `anchors.NODE_LABELS` (every site that reads a
      label off an edge coerces through `label_or_entity`), `owner_label=` on the OWNS
      writer when it can own, and the entity routes open it by a labelled fallback read
      — never an unlabelled scan. Keep `type` on the node as the API's node kind: the
      client draws by it, and it is what let the frontend stay unchanged.

- [ ] **Run the whole scrape inside one `@_with_autodedup` scope.** The person auto-merge
      only groups duplicates touched *together* in one scope, so per-source scopes leave
      cross-source pairs unmerged — Wikidata "Larry Page" beside SEC "Page Lawrence" is the
      bug that taught us this.
      **The decorator goes on the entry point, and a helper added later goes ABOVE it.**
      `@_with_autodedup` sat on `_upsert_affiliate` and `_same_filer` for months, two
      helpers inserted between it and `run_scrape_sec_edgar` / `run_sec_ex21`, so the
      standalone SEC scrape and EX-21 run had no scope at all;
      `tests/scraper/test_scrape_scope.py` now names every `run_*` that must open one.
      **A fetch by exact string must work from BOTH spellings.** The scoped scan
      fetched candidates by a seed's name and its *shortened* variants, so a seed
      written under the fuller spelling found its twin and one written under the
      shorter spelling never could — News Corp's Wikidata retry, two hours after
      EDGAR had written "Lachlan K. Murdoch", created "Lachlan Murdoch" beside it
      (findings item 55). When a matcher compares on a normalised key, check that
      the candidate fetch can reach every spelling that key covers, from either
      side; the direction no string enumerates goes through the full-text index.

- [ ] **Expect re-runs to recreate duplicates** and dedup afterwards. Scraping the same
      company twice from two sources is the normal case, not an error.

- [ ] **Never write past a merge.** A merged node leaves a `MergedId` forwarding row and
      by-id reads follow it; resolve before writing rather than resurrecting the loser.
      The quiet twin of this: an enrichment addressed to a *constructed* id
      (`UPDATE … WHERE id = 'gb-coh:{number}'`) is a silent no-op on the node that
      holds the number under another id — the survivor of a merge, or a GLEIF node
      that never had a twin. `ch-company-data` missed 207 of dev's 238 UK companies
      that way for a year, unnoticed until the SIC codes were the first field nothing
      else supplied (2026-10-24). Look the identifier up and address every holder;
      count the rows that went to one, so the log shows the path is alive.

- [ ] **One edge per pair.** Re-asserting an existing relationship updates it; it does not
      add a second one.

- [ ] **A new node is stamped `created_at`.** Every CREATE carries it; an UPSERT writes
      `created_at = COALESCE(created_at, :now)` so a re-import is not a birth. The
      bulk writer does this for every node it flushes; a writer with its own CREATE
      adds it by hand — `tests/test_created_at.py` lists every creation site and
      fails on one that forgets.

- [ ] **A merge is an id-learning path: re-key the survivor.** Every place a node gains a
      hard id must end with `node_ids.key_on_learning` — the writers' COALESCE stamps do, the
      entity merge does, the person merge did not: a `wd:` person that absorbed its `sec:`
      twin kept `wd:` with the CIK on it, while the same person met under EDGAR's own
      spelling was re-keyed to `sec:` — the id depended on how two sources spelled a name
      (findings item 39, 2026-11-04). Return the id the node lives under, and let the caller
      continue with it (a group's next merge, the endpoint's answer).

- [ ] **A merge's survivor and the id it ends up with are two choices.** The survivor is
      the most credible name (the PSC's 97 against GLEIF's 92), but its id must be the
      best hard id the pair holds (`node_ids._RANK`: LEI, then CIK, then QID). Berkshire,
      Alphabet and SoftBank kept their PSC appointment's `chpsc:` id after the PSC/GLEIF
      join (rebuild 10-31b, findings item 26). The GLEIF delta updates `lei:` ids only, so it
      never refreshed them, and a full GLEIF import twins them. Treat an importer's id as a register key only if it
      keys the entity itself: `gb-coh:` does, while a corporate PSC's id keys its
      appointment and ranks with a uuid. An officer's number looked like a person's key and is an
      entry's, of which one person has up to five: Nelson Peltz, with a CIK, stood under it and
      not under `sec:` as every other filer did (findings item 446). Count how many of its keys one
      real subject has before a key is called theirs. Seed a test with the credibilities the sources
      really stamp: the IT gave the PSC 80, so the GLEIF node won and the bug never ran.

- [ ] **A write that cannot be read back keeps what it replaced.** A merge folds, fills and
      deletes; its log held two ids. When a path destroys information by design, store the
      state before AND after it, so an undo can tell what the path did from what came
      later (`app/merge_undo.py`, findings item 123). And do not identify a record by its
      `@rid` across a delete: ArcadeDB gives a freed record id to the next insert — a
      person written again by an undo had its old id, its edges new ones.

- [ ] **A log row is keyed by the id of the day.** The merge log stores the keeper's id when
      the merge ran; the keeper is later merged into somebody else, or learns a filer number
      and is re-keyed (`wd:…` → `sec:…`). "The merges of this person" asked by its present
      id found none of the earlier ones (findings item 124, step 7). Collect every id the
      node has had from the forwarding rows first, then ask the log — and test it with a
      chain and a re-key, not with one merge.

- [ ] **A lookup that takes "the node of that name" first makes the result depend on what was
      written before.** A proxy table's holder is found as the one entity of exactly that
      name, and only an unknown name was asked at EDGAR. When the finishing steps were
      reordered so that every 13D/G statement is written before any table row (item 249),
      three rows changed: two holders the old order had missed were found through the group
      members the statements write by name (KKR on Box, Eric Lefkofsky on Tempus AI — both
      right), and Leonard Green on Clarivate landed on such a name-only node instead of its
      CIK (findings item 275). A node without a register id is not an answer to "who is
      this": ask the register for it as for a name the graph does not know, and compare a
      reordered pass by the nodes its rows land on, not by its counts alone.
      The same held where the node is minted: a 13D group's member the SGML header names
      without a CIK was written by name alone, 169 of them registrants EDGAR knows by
      exactly that name (findings item 280). Every path that writes a company by a name
      asks the same register question before it writes — the table's holder and the group's
      member alike.

- [ ] **Read the merge log before saying which path wrote a node.**
      Edward H. Bastian became "Ed Bastian" with source `wikidata` between two rebuilds.
      The first analysis said the seat pass had stamped his CIK on Wikidata's person —
      the timestamps fitted. The merge log said otherwise: the person dedup had merged
      the SEC's record into Wikidata's, by its own rule ("keep the Wikidata node"), as
      it had for 90 of the 101 such persons on dev; the fix first chosen would have
      renamed Tim Cook to "Timothy D. Cook" (findings item 279). Only the `source_id`
      depended on the order of the scrapes, and only that was changed: with a register's
      id on the node, the register is the source. A field that records "who was first"
      records the schedule — where it must be stable, derive it from what the node holds.


- [ ] **A rule that reads a legal form off a code must read every way the register writes
      it: left out, abbreviated, written out.**
      The identity check knew GLEIF's "ANHEUSER-BUSCH INBEV" (no form, code R85P) as
      EDGAR's "… SA/NV". GLEIF's "Investor Aktiebolag" writes the form out, EDGAR's
      "INVESTOR AB" abbreviates it, and the name key keeps a Swedish "ab": the two were
      never even compared, and one company stood as two nodes (findings item 267). The
      candidate search and the comparison are two places with the same blind spot — fix
      both, and hold the candidate to the code so that the wider search asks nothing the
      comparison would not accept.

- [ ] **Try a rule on a second case before calling it general — and take what it reads
      from the source, not from a derived key.**
      Item 267's pairing was built on one case, Investor AB, and read the legal form off
      the name key. Asked whether it was general, a try with AG, SA and NV showed the key
      drops those forms: the rule covered the three forms the key happens to keep. Read
      off the name as written, the same dev replay found a second real pair the first
      guard had called absent (Robert Bosch GmbH, findings item 292). A guard that finds
      "only the one expected change" proves the change is safe, not that it is complete.

- [ ] **A check built for the risky path belongs on the safe-looking one too — replay it
      there before deciding it does not.**
      The name check of item 228 guarded links through a security a HOLDER states; a
      node's own CUSIP was trusted. Replayed over those 556 links it found twelve wrong
      ones: GLEIF's ISIN file maps a listed parent's share to its operating subsidiary
      (Wendy's Co → WENDY'S INTERNATIONAL, LLC; Mid Penn Bancorp → Mid Penn Bank). The
      source of an identifier says nothing about what the identifier maps to.
- [ ] **When two names differ, ask when.** "Previous name = the registrant's" described
      both Splunk (the company, renamed after it left EDGAR — the same entity) and Sirius
      XM (a record renamed when a new parent took its name — another entity). The name
      alone refused both; the date of the rename against the registrant's last filing
      tells them apart (findings item 240, on the user's question). Two traps on the way:
      a register's "last filed" counts what others file ABOUT the company (a holder's
      13G seven weeks after Splunk's rename), and a "last update" is not the day of a
      change — use a dated event or refuse.
- [ ] **A thing filed in a series is identified by the series, and the series says so
      itself.** A 13D group was found by its lead filer, then by its roster (two shared
      parties, half the smaller one). Both fail when the person behind it changes: Alice
      N. Schwartz died and her son files the family's Bio-Rad schedule with other trusts;
      Janet L. Cohen handed Symbotic's to her co-trustee. One block, two groups. Guessing
      from overlap ("any shared party") could not be proved — at Mechel the shared party
      really is in two schedules. The statement's own note could: "Amendment No. 9 …
      Amendment No. 6 filed on July 18, 2025". Before inventing a similarity rule for
      successive documents, look for where the newer one cites the older; and keep a
      second, independent condition beside a citation read from prose — the days alone
      joined 13 unrelated pairs on dev, days plus one shared party exactly the two
      (findings item 335, on the user's question whether it can be proved).
- [ ] **A rule that fits the case at hand is measured on every document of its kind before it
      is believed.** Mid Penn Bancorp's schedule changed its filer, and the new one's notes
      name the original schedule only. "The same original and a shared party" was right for
      every group on dev. Read over the 4,527 Schedule 13Ds in the store it was wrong at one
      issuer: at Mechel two of a family opened a schedule each on one day, with the same company
      in both. The number of the amendment did not tell them apart either (hers No. 1, his
      No. 2); who files the later one did. The same reading showed that the older proof, a day
      that is named, had joined the schedule of a third of the family to hers, which the number
      tells apart (findings item 383). And a rule that held may stop holding when MORE is
      written: "half of the smaller roster" had never met Mechel's other family member, whose
      statement was one line until its ten signers were read (item 394). When a change brings
      new things of a kind into the graph, ask of each rule that tells that kind apart whether
      it still does.
