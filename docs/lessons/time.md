# Lessons: Dates, endings and history

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Precision](#precision)
- [Endings](#endings)
- [As of a day](#as-of-a-day)
- [Time travel](#time-travel)

## Precision

- [ ] **Dates carry their real precision.** UK PSC publishes month and year only; storing
      a fabricated day makes two different people look like the same one.
      A source may write the coarse date as a full one and say beside it how much of it is
      meant: Wikidata's year is its 1 January, its century 2000-01-01, with `timePrecision`
      next to it. Seats were read with it, births and deaths were not, for a year (findings
      item 372). When one field of a source has a precision, every date of that source has.

- [ ] **A value kept at its source's precision is compared at the precision both state.**
      Whatever reads the field across sources — a dedupe, a conflict check — must not
      compare the strings: the register's `1957-08` and Wikidata's `1957-08-11` were
      "two different birth dates", so Masayoshi Son stayed two people, flagged likely
      distinct. And a signal counts only for the records that carry it: a same-name
      group merged whole once two members shared a birth month, the member without any
      date included. When a new source's persons carry a date, count on its own data how
      often two different people would agree on it (name + month: 13 namesake pairs in
      6,102 officers, ~1 in 240 of those sharing the month) and say at which size the rule
      stops holding (findings item 122).

## Endings

- [ ] **An entity's end is a fact the source may state — read it, where the source puts it.**
      Wikidata's P576, GLEIF's `EntityExpirationDate`, Companies House's `CompanyStatus`/`DissolutionDate`
      all existed for years before anything read them (2026-10-25), so a dissolved
      company read as live. And the field a schema offers is not always the one the source
      fills: GLEIF's `EntityExpirationDate` is empty in every one of its 258,385 ended records,
      the end lives in `LegalEntityEvents` (DISSOLUTION, MERGERS_AND_ACQUISITIONS, ABSORPTION,
      BREAKUP with an effective date) — measure the field on the whole golden copy before
      trusting the schema (findings item 85a, 2026-11-09: a year of reading an empty field).
      Two traps in the events: the survivor of a merger carries the same COMPLETED event as the
      company that ceased (3,922 ACTIVE records), so an end event dates an end only on an
      INACTIVE record; and a company can be acquired and live on, so the latest end event is
      the end. A state (LIQUIDATION, BANKRUPTCY) is not an end — but it is a dated fact worth
      keeping on its own (`gleif_events`, item 85d): without it a company in liquidation reads like
      any other, and 17,297 ended GLEIF records that hold only such events say nothing at all.
      Keep the register's recorded day beside the event's own: a tenth of the proceedings in
      progress have no effective day. Then the sibling path of item 84:
      the end a register states about a record that sits on another register's live filer
      (a delta retiring an LEI joined to a CIK) must pass the same veto as the join
      (`legal_identity.filed_after`), else the dissolution rule closes a living company's edges.
      And an end has a KIND the reader should keep: GLEIF's event type says whether the company
      was wound up or merged into its successor (`end_kind`, item 85c) — "Merged into X" and
      "Dissolved" are different facts to a reader, and `until_reason` on what ended with it
      follows (`merged` / `split` / `dissolution`). The rest of this item: a dissolved
      company read as live, kept open holdings and seats, and time travel hid it before
      its incorporation but never after its end. Write the date to `dissolved_on` (the
      source's precision, fill-only), `active = false` beside it, a register's own
      status wording to `company_status`; a per-company writer then calls
      `app.dissolution.end_at_dissolution`, a bulk importer leaves it to
      `manage.py heal-ends-at-dissolution --apply`, which every bulk chain runs after
      the dedup ([finishing steps](pipeline.md#finishing-steps-and-commands)). Until 2026-10-27 no chain did, and
      dev's Altaba, dissolved in 2019, still held 104 open edges. **An edge written LATER
      onto a company already known dissolved** is closed by the scrape scope
      (`graph_writer._end_dissolved_after_scrape`, after the dedup) — the 2026-10-27
      rebuild replayed the SEC scrapes after the chain's step and Altaba had 105 open
      edges again. **A new OWNS / HAS_ROLE writer calls `_record_edge_parties` first**:
      the scope learns which companies an edge landed on from that call, not from the
      upserts — the Exhibit 21 runner only resolves its parent, so until 2026-10-29 the
      next rebuild still left Altaba's 78 Exhibit 21 holdings open (the conformance test
      lists every edge writer). A writer that matches only open edges must also match the spell the
      rule closed, when the filing is dated inside it, or every re-read draws a second
      edge (`sec_writer._dissolution_closed`; seats do this through `_same_seat`).
      A knowledge base never writes `active = true`: null means no register has said.

- [ ] **A source that never states an ending still needs one.** Insiders file nothing when
      they leave, so a roles list only grows. Close seats only from an explicit statement
      (a "Former …" Form 4, its box "no longer subject to Section 16", an 8-K Item 5.02
      naming a person we already list) — never from silence, and never by minting the person
      the statement names.

- [ ] **A stated ending is history, also on a database built after it.** A writer that only
      closes what it already holds makes the graph depend on WHEN it was built: Verra Mobility's
      CFO filed "Former Chief Financial Officer" the day before a rebuild — the old database kept
      him with a closed seat, the new one never showed him. Where the source states the seat and
      its end (the person's own Form 3/4), write the seat closed (findings item 74, 2026-11-07).
      **And read it twice**: a statement of an end is filed after that end, so a seat without a
      known start, dated by the filing, touched no stored seat and was written once more at every
      scrape. What it states is the time before the end (findings item 472). A form that
      states none is dated by the day it is about, not by its filing: a director's last
      Form 4 comes days after the 8-K's end, and stood as a return that ended again at every
      scrape. One reading shows neither; only a second one over the same database does.

- [ ] **When statements stop, look for the end where the thing stated about ended.** A
      holder's silence proves nothing — after a takeover nobody files again because the
      shares are gone (SoftBank's 83.8 % of Sprint stood live six years after the merger),
      yet the acquirer's own last word stays true (Roche's 100 % of Foundation
      Medicine). The end is a document of the issuer's: Form 25-NSE under Rule
      12d2-2(a), a Form 15 with at most two holders of record — read the class it
      names (notes, preferred stock, warrants or a SPAC's units are not the common
      stock) and the guards around it (a successor issuer took the class over; the
      issuer is still filed on). Measure the rule over the whole population before
      writing it: the first draft closed eBay-like acquirers and kept SoftBank because
      it keyed on "a 13D shortly before" (findings item 99). **Ask on whose list a guard's
      paper stands**: the successor's registration was looked for on the old company's, and
      Sysco's new parent filed it on its own, so five holders ended whose shares had been
      exchanged one for one (findings item 484). **And apply it to everything
      that rests on what ended, whichever form states it**: the rule knew the 13D/G, later
      the issuer's table, and three insiders stayed holders of LinkedIn, NV Energy and
      AuthenTec by a Form 4 of years before.

- [ ] **Silence says something only where there would have been speech.** A manager's quarterly list
      names every position it has, so a list without one looks like a sale. It is one only if that
      list would have named it. Of 314 old 13D/G holdings on dev missing from their holder's newest
      list, 95 had never been shown to stand on one: the report counted options, notes or shares
      listed abroad. Others were missing because a part is kept confidential or reported by another
      manager, or because the security had left the exchange and stood on nobody's list. So ask
      for the same paper when it did speak, and for somebody else's that still does
      (`own_lists`; the user, 2026-12-31). The same holds the other way round: a list's figure
      replaces a report's only where the list had carried what the report counts.

- [ ] **An end known only "by then" keeps the first paper's day.** A holder the ownership
      table of 2026 leaves out has left by then; the table of 2027 leaves it out as well. A
      rule that ends the holding afresh at every reading dates it by the newest paper, and
      the holding grows a year longer with each (findings item 478). And a paper that is
      gone, too old now or did not arrive is no reason to open what it had ended: ask what
      it was that ended the holding, and whether this run has looked at it.

- [ ] **What is worked out by today's numbers stops at a thing's end.** A holder's count
      divided by the newest share total is a better figure for a holding of today and a wrong
      one for a holding that is over: the old BlackRock's 16.2 % of MasterBrand, reported by
      its new parent since March 2025, read 10.1 % by the total of November 2026, and so did
      293 others. The calculation left out what had ended, as it should, but ran before the
      rules that end a holding. Where one step works a figure out and a later one ends the
      thing, the later one puts the figure right, in every place it was written: the edge, the
      claim, the history, and what the run has still to write (findings item 480). A thing's
      next statement ends the calculation as well. No rebuild shows that, because it reads
      every statement once: ask what the second and the third reading of a live server find.

- [ ] **A guard's answer about the whole is no answer about a part.** "Somebody still
      reports holding this company" rightly keeps an ended class from closing everything —
      and was taken as the answer for the ended class too. Liberty Media's Liberty Live
      shares were struck in December 2025; its Formula One shares are held on, so a fund's
      9 % of the Live stock stayed a holding of today. Where the document names the part
      (the class, the series, the fund), ask the guard's question about that part. Make the
      two sides unequal on purpose: the holding must name exactly what ended, while anything
      later that MAY name it — an unread title, a spelling, the bare "Common Stock" — keeps
      it open. And look for the same name ending twice: a class exchanged for a new one of
      its name ends at the last notice, not the first (findings item 351).

- [ ] **A document speaks as of the day it names, not the day it was filed.** A guard
      that asks "was anything filed since?" must read what was filed. Semler
      Scientific's shares ceased on 2026-01-16; a holder's first 13G arrived on
      2026-02-11 about 2025-12-31, its exit in May — and "a 13D/G filed since" kept
      three holders the owners of a company that no longer had shares (findings item
      244). Compare the date of event, and whether the document reports anything at
      all; fall back to the filing date only when the document cannot be read, and
      let an unread document keep things as they are. The filing deadlines move too:
      a grace built on the annual 13G/A of February did not fit the quarterly
      deadlines in force since 2024.

- [ ] **A series can be stopped.** The newest value of a series is not its current value
      until you have checked how old it is. Berkshire's plain `dei:EntityCommonStockSharesOutstanding`
      series ended in April 2011, when the issuer moved to per-class reporting with a
      dimension — which the aggregated XBRL endpoints (companyfacts, companyconcept) drop
      entirely. A fetcher that takes "the latest value" was handing out a fifteen-year-old
      count. Date every value you divide by, refuse one older than the thing it measures
      allows (15 months for a quarterly filer), and read the primary document instead.

- [ ] **A filing rule has a date — read silence by the rule in force after the filing.**
      How long a statement speaks for a holding follows from when the next one is
      due, and that changed: a 13G was restated every February until 2024, and since
      the SEC's 2024 rules only after a quarter with a material change. A window
      fixed to the old cadence dimmed 126 dev holdings filed since 2024 whose silence
      meant "no material change" (findings item 33). Date the rule and test both sides
      of the change.

- [ ] **"Since the document" is not "everything the document does not say" — check the
      filing calendar.** A rule that completes one document with what was filed after
      it assumes the other documents come later. The ownership-table pass read the
      13D/G statements filed since an issuer's proxy and wrote the table's other
      holders as "in no 13D/G"; but the yearly 13G/A is due in February and the proxy
      comes in March or April, so a holder's newest statement is nearly always a few
      weeks older than the table: 501 of 525 such holders had one (findings item 157,
      measured 2026-11-26). Twice in that analysis "the source does not say" was
      concluded from our own data — the filing "names no class", "only the footnotes
      tell who controls whom" — and twice the filing said it. Before writing that a
      source is silent, open the source; and before paying for a full read (an
      issuer's 13D/G feed: 80 requests), look for the index that lists the answer in
      one (`efts search-index?ciks=…&forms=…`).

- [ ] **A rule keyed on "newer than the reference document" changes what it covers the
      day that document is replaced — run it on both sides of the date.** The table pass
      read every 13D/G filed since an issuer's proxy with no name check, and an older one
      only when EDGAR's index named its filer as a row of the table does. The Dolby
      family's joint 13D/A of 2026-02-13 was read for ten months; on 2026-12-17 Dolby
      filed its next proxy, the statement became "older", the index's one party ("Dolby
      Dagmar", her own row 1.2 %) matched none of the family's rows, and the rebuild lost
      the voting group and the company's controlling holder. 126 of dev's 191 voting
      groups stood on the same side of that date (findings item 296). Two rules for one
      kind of document, split by a date that moves, must give the same answer for a
      document just before and just after it — test the pair. And an index that lists
      ONE party of a joint filing is a way to find the filing, never to decide by name
      who it speaks for: read the cover.

- [ ] **An ending the reader gives is written by every branch of the writer — grep the
      field in each call that writes the same edge.** The 13D/G reader ends a statement
      the day its filer's newer one reports no position (`until`). The writer passed it
      on for a single holder and not for a group: its call for the group's edge names
      each field, and `until` was not among them. Six groups that had filed their exit
      stood open on dev — 5AM Ventures on Avenzo (13D/A of 2026-05-06), American
      Industrial Partners on V2X, Viking Cake on Black Rock Coffee, JLL and Warburg
      Pincus on Builders FirstSource since 2017 and 2016, Gores Sponsor II on Verra
      Mobility since 2019. Found by comparing each open group's date with EDGAR's index
      of the issuer's filers, not by any test (findings item 307, 2026-12-21).

- [ ] **An ending is matched to what ended, not only to who reported it.** The reader
      ended a filer's statement with the filer's newer "no position" — keyed by the
      filer. A filer with two classes files two schedules the same day: John C. Malone's
      0 % of Liberty Media's Series B ended his 3.5 % of Series A, on the day before
      both were filed. The obvious key, the class title, is wrong the other way: an
      exit amendment words the class otherwise than the statement it ends at 21 of 161
      multi-class issuers on dev (23 statements), and a strict match would have left
      those open.
      What separates the two is time: a statement is never ended by an exit filed the
      same day about other shares. Scan the real feeds for the rule you are about to
      write before writing it — the first rule thought of here failed that scan
      (findings item 325, 2026-12-21).

## As of a day

- [ ] **A list is not a start date.** A document that lists holdings *as of* a date (an
      Exhibit 21, a 13F, a register snapshot) gives an as-of `source_date`, never a
      `since`: storing the filing date as the start made News Corp's FY2026 Exhibit 21
      "acquire" 200 subsidiaries in 2026. Where older lists exist, their unbroken run
      gives a lower bound — store it with `since_basis` saying so.

- [ ] **A day in a text dates what its sentence speaks of.** The first "as of" in front of an
      ownership table was taken for the table's day. In 121 of 723 proxies it was another's:
      a stockholders' agreement of 2021, the end of an audit in ten months, the options of a
      plan at the year's end (findings item 462). Read by sentence, rank the sentences by
      what they speak of, and take none when no sentence speaks of the thing you date. Then
      take each part of such a rule out and count the real documents that change: more than
      ten parts of the first version changed one filing's day between them, and went.

- [ ] **A place has a date: take the filer's newest statement of it, in its own context.** The
      annual report is a year's snapshot — Liberty Media became a Nevada company three months
      after its 10-K said Delaware, and the join with GLEIF (Nevada) was refused; its 10-Q
      and 8-Ks said Nevada (findings item 23, 2026-10-31). A joint filing carries one cover
      per registrant: pick the one tagged with the filer's id, not the first.

- [ ] **The newest statement is the one of the newest day it speaks of, not the one filed last.** Sources
      correct old periods late. Royal Bank of Canada filed its 13F of September 2026 and two days
      later a correction of June's; by the day of filing June's was read, and the holding stood as "not
      confirmed" (2027-01-01; so did three more of Berkshire's 303 managers). Sort by the period first and the filing day
      second. And ask what a correction does to what it corrects, in the real ones: of 44 13F amendments
      marked "new holdings" 35 add a few rows to the list and nine state all of it again.

- [ ] **A source has the better word for a time, not for good.** A holder's own 13D/G goes before
      the row of the company's table: it has the day and the count. Nobody asked how old it was.
      So Exor's of 2016 kept CNH's table of 2026 off the page, and the next step dimmed the
      statement for its age: two rules, each right by itself, and no figure of today for 92 rows
      at 70 companies (findings item 481). Where one rule says whose word counts and another when
      a word is out of date, the first has to ask the second. And see what the old word leaves
      behind: written over the statement, the row stood beside the statement's count of shares.

- [ ] **A rule "as of a day" must work for today.** The Exhibit 21 "of the fiscal year
      containing D" exists for no D that is today, so the subsidiary evidence of
      `legal_identity` never fired for a maintained GLEIF record (findings item 19). Test a
      dated lookup with D = today as well as with a past D.

- [ ] **"Has an end" is not "has ended".** A source can state an end that lies ahead: a
      December 8-K says the CFO leaves in February, GLEIF states a relationship "until 2065",
      a Wikidata term runs until next October. Every read asked `until IS NULL`, so HubSpot's
      CFO was gone from its page two months early, and a journey to the same date still showed
      the seat as held (findings item 415). Ask `edge_filters.not_ended()` or
      `has_ended()`, never whether a date is there. A writer has to decide what a second
      statement does to such an end: the newest filing's day stands, also when an older one
      is read after it.

- [ ] **Never write the current year into a cut-off.** "Recent" is counted from today's
      date: the DEF 14A reader's window was `2026 - 4`, which stops moving on 1 January
      2027 (findings item 48). Take `today` as a parameter so the test can set the clock.

- [ ] **A periodic document has a first one, and something before it.** A reader of
      the annual list said `no_annual_filing` for a company that had gone public five
      months earlier: SpaceX's subsidiary list was in its S-1 (Exhibit 21.1), the same
      rulebook item a 10-K carries, and its first 10-K was months away (findings item
      77). When a source's regular document does not exist yet, ask what the source
      filed instead — the registration statement, the incorporation filing — read it
      only until the first regular one exists, and date it by its own filing.

- [ ] **"Young enough" does not mean "still reported".** An age limit tells that a series
      has stopped only once the limit has passed. A company that goes public or adds a
      share class stops reporting one plain count and starts counting per class on the
      cover; its last plain value is then served for fifteen more months. HMH Holding's
      was the 1,000 shares of the shell before its IPO, so 500 shares would have been half
      the company; Ethos Technologies' eleven insiders read two and a half times too high
      (findings item 329). Where the source names the filing each value came from, ask
      whether the newest filing is among them — a stopped series is known the day its
      successor is filed, at no request.

## Time travel

- [ ] **Make it work for time travel.** The graph and the panel can be shown *as of*
      any year (`/search/entity/{id}/full-profile?as_of=`), and they can only be as
      right as the dates a source writes. Before shipping, check every edge the source
      writes against these rules:
      - **A start**: `since` only when the source states when the relationship began
        (GLEIF, PSC, a first 13D). A lower bound gets `since_basis`. An as-of list
        gets only `source_date` (see the item above). The profile treats each one
        differently: a stated start hides the edge before it, while a lower bound or
        a bare `source_date` marks it as "not documented for that year". **Look at
        the register's first year, not only its first day**: a new register is filled
        by existing companies on their next periodic filing, so a "notified" date
        inside that year on a company that predates the register is the filing's day,
        not the start (UK PSC: 54,815 records on 2016-07-01 — the confirmation
        statement's first day — against a handful on 2016-04-06; marked
        `register_first_year` since 2026-10-18). Telling them from real starts needs
        the incorporation date, which may come from a *later* import — then the rule
        runs at the end of that import, and the refresh must keep the mark when a
        touched record restates the same day.
      - **An end**: when the source says a holding or role is over, close the edge
        with `until` (+ `until_reason`), never delete it. A deleted edge is missing
        from every past year too. A 0 % amendment is an exit, not a 0 % holding.
        What says why it ended goes with the end: a write that opens the holding
        again, or ends it on another day, takes the reason and its document off
        (findings item 386).
      - **"As of" vs "said on"**: the day the facts were true (13D/G *date of event*
        → `event_date`, a register's snapshot date) is a different fact from the day
        they were published (`source_date`). Store both; never use one as the other.
        And neither is the *start*: the PSC importer wrote `notified_on` as
        `source_date` for two years, so a 2016 appointment confirmed by every
        snapshot since read as 2016 evidence (fixed 2026-10-18 — the snapshot date).
      - **Precision**: a month-only or year-only date stays that way (`2023-04-00`,
        a bare year). A made-up day moves an edge across a year boundary.
      - **A snapshot source forgets**: a golden copy or register dump shows today,
        and what ended is simply gone from it. Look for the source's archive of
        old snapshots (GLEIF keeps every publish since 2018, `gleif-rr-history`
        diffs one a month); deltas usually only cover the last days.
      - **A register record has a status of its own — read it.** Beside the fact
        (GLEIF's `RelationshipStatus`: does the relationship hold) the record says
        whether anyone still maintains it (`Registration.RegistrationStatus`).
        LAPSED = "not renewed by its NextRenewalDate": the ACTIVE on it is the last
        word, not a current one — Metaswitch "consolidated by Microsoft" since a
        record last updated 2023-06-02, sold in 2025 — and it was a fifth of all
        GLEIF relationship records, a quarter of the ownership edges, read as
        current for a year. Draw such an edge `stale` (dimmed, dated by the
        record's last update), never closed; ANNULLED/DUPLICATE records are no
        statement at all. Count the statuses over the whole file before deciding
        (`~/.cache/gleif-audit/scan.py` is the shape), and stamp them on EVERY
        path that writes the source — the delta had carried the entity status
        for months while the full load did not.
      - **An archived snapshot can be broken, and records flicker.** Diffing
        snapshots turns every missing record into an ending, so check two things
        before believing one. A **dip** (smaller than the month before, back the
        month after) is a broken publish: GLEIF's 2023-08-01 file had 281k records
        between 399k and 400k and would have ended 120k relationships. A real
        clean-up stays down (2019-09, −10 %), so "any shrink" is the wrong test,
        and a fixed floor latches: after one real drop it skips everything after.
        And a record that vanishes and returns with the **same stated start** was
        lost by the file, not ended: 63,273 of 85,001 GLEIF gaps. Join those.
      - **A stated date can be a placeholder.** Before trusting a source's start
        dates, count how often they equal another date on the record: the record's
        own registration day, the identifier's registration day, the founding
        day, the accounting-period start. Then look at the most frequent days.
        GLEIF: 10.7 % of starts are just the child's LEI registration day
        (Barclays Bank "since 2012", owned since 1985); 1 January and 31 December
        pile up; 2017-10-02 alone has 1,725. A placeholder becomes a lower bound
        (`since_basis`), never a deletion, and the claim keeps the date as stated.
      - **A source can refute itself.** Its other records may contradict a date:
        a company GLEIF lists as the top of a tree has no parent, so "Microsoft
        owns Activision since 2001" falls to King.com naming Activision its
        ultimate parent until 2026. The claim keeps what the source asserted; the
        edge stops believing it, and no merge or delta may bring it back. Measure
        the false positives before shipping (Barclays Bank: its subsidiaries were
        wrong, not its parent record) and choose the failure that weakens a fact
        rather than one that asserts a false one.
      - **Stake history comes for free — above 5 %.** Every claim write keeps the
        statement it overwrites when a holding at or above 5 % changes (data-model,
        *Stake history*); you need do nothing but pass the statement's date
        (`event_date`, else `source_date`). Below 5 % an edge still holds only the
        latest numbers, so a past year shows today's stake. If the source publishes
        history (amendments, annual lists, archived snapshots), say in the source doc
        what is kept and what is lost. **A run must state a holding once**: two
        documents of one source written into the one claim per (pair, source) in a
        single run — the 13G/A, then the Form 4 — recorded a 28 → 20 → 28 flap as
        history on every run, a ping-pong that had been silent before history
        existed (since 2026-10-26 an SEC claim is keyed by filing family, so those
        two are two claims and two series; the rule stands for two documents of
        one family). Wrap the runner's write phase in `one_statement_per_run()`
        (`app.stake_history`): the stored claim is read once, the rows are computed
        at the end against the run's LAST write. Any runner that can write a claim
        twice per run needs it. And a statement dated BEFORE the one it replaces
        writes no replaced row — history is ordered by `as_of`, not by when you ran.
      - **The timeline words what you write.** The panel's Timeline tells
        transitions (a start, an end, the day a holding stopped being confirmed),
        and every sentence it shows comes from a code on the edge:
        - An end is worded by `until_reason`. The known codes are
          `gleif_inactive`, `gleif_dropped`, `ceased`, `withdrawn` and `dissolution` (a 13D/G
          end is worded by its `filing_type`); anything else reads "the source
          records the holding as ended". Reuse a code that fits; a new one gets
          its sentence in the frontend in the same change (`END_REASONS` in
          `TimelinePanel.tsx` + `timeline.endReason` in every locale). Never word
          an end as a sale unless the source says it was one.
        - A dimmed edge is four fields, not one: `stale = true` plus
          `stale_reason`, `stale_since` and `stale_source_url`. Without
          `stale_since` the row gets a badge but no dated "No longer confirmed"
          entry. A new `stale_reason` code gets its sentence in
          `timeline.reason`, as above. Grep for every `stale = True` /
          `"stale": True` of the writer and set the reason beside each: #400 gave
          the GLEIF import's single-record edge its reason and missed the folded
          direct+ultimate edge three screens below, so 81 edges went grey without
          a timeline entry (findings item 32). `manage.py quality-report` counts
          them (`stale-without-reason`); run it after a new writer's first import.
        - Every path that confirms the pair again clears all four with
          `STALE_CLEAR` / `STALE_CLEAR_CYPHER` (`edge_schema.py`), never
          `stale = false` alone — un-dim paths sit in several writers; grep
          them all.
        - A stated price goes in `value_usd` beside the stated `since`; that
          is what reads "Acquired … for $X bn".
      - **Test it**: one IT that writes the source's edges and reads the profile
        with an `as_of` before, inside and after the dated range.

- [ ] **"The newer one replaces it" needs the dates compared, wherever the thing is found by
      something other than its filer.** A holder's statements are read newest first per
      filer CIK, so "one statement per filer" kept the newest. A 13D group is found by its
      ROSTER, and a family files under several CIKs: W. R. Berkley's July statement (under
      the son, naming the father's estate) was written, then March's (under the father) —
      and the older roster replaced the newer: the estate out, the dead man in, the holding
      dated March. Nothing compared the two filing days, because one filer never has two.
      When identity is a set, a name or a match, an update must check it is not older than
      what stands (findings item 304).

- [ ] **"Replace" loses the history twice: once by deleting, once by skipping.** A 13D
      group's newer statement replaced its roster, and the lines of the parties who left
      were deleted; an older statement met afterwards was skipped whole, so that it could
      not undo the newer one (item 304). Both were right for the present and together left
      no past: Bio-Rad's group showed Norman D. Schwartz and nothing of Alice N. Schwartz,
      who led it until 2026. A relation a source restates as a list has a period like any
      other — end what the newer list drops instead of deleting it, and let an older list
      add what was true on its day without touching what is true now. Keep what the order
      of reading must not change (the days of the lists read) so that oldest-first and
      newest-first give the same lines; test both orders and one read between two
      (findings item 339).
      **Then read the lists nobody opens.** Reading each filer's newest statement gives the
      history only of what happened to be met: Vail Resorts lost four names in one night.
      Three things the full reading taught. Match a list to its group through the list next
      to it in time, not through today's: a roster that changes a little each time shares
      little with one two years older. Look for a party among those already there before
      anywhere else, or every spelling is somebody who left. And replay the pass on a copy of
      the real data and look at who is *renamed* and who stands *twice*, not only at the
      counts: the counts were right while a company had been taken for a man through a number
      the filer had put in the wrong place.
      **And ask what each list is about before reading two as one.** Bio-Rad's family files
      one schedule for Class A and one for Class B, under one number, with most of the same
      parties: matched by the parties alone, those of Class B's had "left" Class A's. Test
      the difference on all the data before choosing how strict it is: comparing the whole
      class title looked right on the 28 companies with a former member and dropped five
      true statements among all 198; comparing the letters dropped the three false ones only
      (findings item 357).

- [ ] **An age limit asks about a day: say which.** "A table older than 18 months says nothing
      about today's holders" is right, and left the page of a company that no longer exists
      with one former holder: nobody asks about today there. The limit counts from the day
      the question is about, which for something that is over is the day it ended. Find that
      day from what the source did, not from its latest word (a registration is revoked
      seven years after the bankruptcy), and leave alone what may still go on: a company
      that files its quarterly report has an old table, not a last one. And what comes in
      through the wider door must bear its own age: the rows of an old table stood at full
      strength beside this year's until they were dimmed like an old statement (findings
      item 444).

- [ ] **A rule that needs two facts runs wherever either can arrive.** A seat ends with the
      death of who holds it: that takes the seat and the date. The writers applied it, but a
      merge brings one from each entry, and a contributor types the date in; there the seat
      stayed open. List every place that can bring one of the two: the writers, an edit, a
      merge. Then list what takes one away. What a rule worked out is no statement of a
      source, so an undo of the merge leaves it out of what it compares and applies the rule
      to each entry again, and a date corrected by hand moves the end with it (findings item
      449).
