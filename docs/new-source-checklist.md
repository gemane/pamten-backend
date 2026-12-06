# Adding a source: what to take, and what to be careful of

[`scraper-plugin-guide.md`](scraper-plugin-guide.md) is the *mechanics* — the module, the
flags, the runner, the registry. This is the part that is not mechanical: what a source
should contribute, how its records find the companies already in the graph, and the
mistakes this project has actually made.

Work down it in order. The early sections decide whether the later ones are worth doing.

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
   (Local ArcadeDB for the IT suite: one docker container — see the ops docs.)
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

---

## 1. Before writing any code

- [ ] **The data licence permits use and redistribution.** MIT/Apache-compatible or an
      open government licence. A source that forbids redistribution cannot go in the graph
      at all — the graph is published, and federation ships it to peers.
- [ ] **Attribution requirements are recorded**, in `KNOWN_SOURCES` and in
      `scraper-plugin-guide.md`'s licence section. Some licences (ODbL, CC-BY) require it
      on display, not just in a file.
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
- [ ] **You can say what this source is authoritative for.** "Company registrations in
      Ireland" is an answer. "Company data" is not, and it is how a low-quality source ends
      up overwriting a register.
- [ ] **Its `credibility` and `quality` band are decided** (`sources.py`): `statutory` >
      `official` > `aggregated` > `community`. The number decides who wins a name conflict,
      so pick it against the sources already there rather than in isolation.

## 2. What to take

Map the source onto the model in [`data-model.md`](data-model.md) before writing the
parser. Anything that does not map is either a new property (document it) or noise.

- [ ] **Identifiers first** — LEI, CIK, Companies House number, Wikidata QID. These are
      what make the record findable and mergeable later; a company with a name and nothing
      else is a duplicate waiting to happen.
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
- [ ] **Ownership** — `stake_percent`, `ownership_type`, and `since`/`until` where the
      source states them. Bands ("more than 25%") are common: store what is stated, do not
      invent a midpoint.
- [ ] **A reported "ownership" percentage may be power, not property.** Registers of
      *beneficial* ownership (SEC 13D/G, and the UBO/PSC family) count shares a holder can
      vote OR sell, so a party to a voting agreement reports the whole pooled bloc: Altria's
      13D/A states 51.9 % of AB InBev, and 8.1 % is its own. Read the power rows (sole/shared
      voting and dispositive) and judge by their SHAPE, not by how many parties filed: votes
      beyond everything the holder can dispose of are somebody else's shares → that figure
      is `voting_power_pct`, never `stake_percent`. Altria files alone, and the co-filer
      test alone made it AB InBev's majority owner. And never *derive* other holders'
      voting from someone's bloc: pooled votes dilute nobody; only extra votes per share
      (a dual-class issuer) do, and then only the source's own class votes say by how much.
- [ ] **A statement of what one may be deemed to own repeats shared holdings.** A Form 3/4
      counts every block the reporter may be deemed to beneficially own, and a family's
      trust is in every member's filing: summed per member, America Movil's Slim family held
      169 % of Series B (findings item 111, 2026-11-12). Before summing positions into a
      stake, ask whether another filer reports the same position — the same holder, the same
      count — and write it once, from its holder. A table does it within one document:
      Skydance's 10-K/A lists Harbor Lights and David Ellison (its controller) both at 100 %
      of Class A, Molson Coors four voting-trust parties at 96.2 % (findings item 86) — equal
      rows that add up past 100 % are one block.
- [ ] **"The largest percent on the row" is only a stake among securities of one kind.**
      The ownership-table reader took the largest class percent (right for Class A beside
      Class B). QXO's proxy states Jacobs Private Equity II at 35.7 % of the common and
      90.0 % of the Convertible Preferred — and the footnote says the 35.7 already counts
      the shares the preferred converts into; the 90 was stored, classless, and the company
      summed to 102.3 % (findings item 116, 2026-11-14). When a document states several
      percentages for one holder, ask what each is a percentage OF before picking one, and
      store the security's name with the figure whenever the document has more than one.
- [ ] **A header cell says what a column is only together with the cells around it — and a
      table can say it per row.** The ownership-table reader lent a percent column the
      class of the column to its left when its own header named none (right for "Class A
      Shares | Percent of class"). Under a heading of its own — "LLC Units Beneficially
      Owned", "Issued CPS" — that made Malibu Boats' 98.6 % of the LLC units 98.6 % of the
      Class A stock; and a "Title of Class" column, which names the class on every row or
      once above a group of rows, was not read at all, so Liberty Global's three rows per
      holder became three holders named "c/o Liberty Global Ltd." and "Clarendon House"
      (findings item 117, 2026-11-21). Replay a reader change over every document of the
      kind you hold (663 cached tables here), old against new, and read every changed row:
      the first version of this fix merged Vanguard into GAMCO at Lennar and undid a
      verified fix at LENSAR, and only the replay showed it.
      The same replay is where a rule's blind spots show: the fix for a holder named above
      its address row (findings item 150) first took "Significant Shareholders" for The
      Vanguard Group and a fund's ticker for its holder — a cell that begins with a name and
      ends with an address is not an address line. Search the replay's OUTPUT for values of
      the wrong kind too (a name that starts with a digit, a place, a heading): 26 holders
      named "50 Hudson Yards" or "Malvern, PA 19355" had sat in it since the reader was built.
      One pattern doing two jobs is a third blind spot: "c/o …" sat in the pattern that cuts
      "and affiliated entities" from a name, and the same pattern set the row's group flag —
      so a person named with a postal address was a "group" and never written (findings
      item 152, eight holders). When a pattern is reused for a decision, read what else it
      matches.
      And the replay compares EVERYTHING the reader returns, not only what the writer
      uses today: that replay looked at the rows of 5 % and more, so a rule that refused
      every percent header stating a figure ("Percentage (* Less than 1%)") passed — the
      director tables it emptied hold no 5 % row. Their record date went with them, the
      statements pass began later, and Whirlpool lost a 13D filed in between (findings
      item 142, 2026-11-22). Count all rows and every derived field, old against new.
      And a row with a name and a figure is not always a holder: Figma's and Reddit's
      proxies print "Shares subject to voting proxy" and "Total" under the founder's own
      row — another holder's shares and the sum of the two — and both were read as holders
      of 32.3 % and 98.1 % of the Class B (findings item 168, 2026-11-29). No node bore
      such a name, so nothing was written, which is why it went unseen until the footnote
      reader listed the tables as over 100 %: check what a reader returns before the
      writer's name lookup filters it.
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
- [ ] **Before caching a document, log who asks for it twice — the scope of the cache
      follows from that.** EDGAR's filer record was 67 % of a scrape's requests, and a
      cache of some hours was the obvious idea; it would have brought back the stale
      `filings.recent` the record is uncached for. Logging each request with its scrape
      showed 657 of 663 repeats INSIDE one company's scrape, 0.2 s apart — a holder's own
      record, once per holding — and 6 across companies. A memo that lives for one scrape
      takes them all and can serve nothing stale (findings item 135, 2026-11-23). And
      route every reader through the one function the memo sits in: three built the URL
      themselves.
      The same log for a pass over the whole graph gave another scope: there the repeats
      are across companies (the big holders, at issuer after issuer), so the pass keeps the
      records it used last for its run — and a bound, once one record was weighed (1–2.6 MB;
      all 1,700 of a pass would be gigabytes). A pass that writes can be measured on the
      shared database without writing: send every statement to ArcadeDB's `/query`
      endpoint, which refuses a write itself. And hold the "one function" rule against
      every module, not the one the memo lives in — four more readers built the URL
      themselves in the modules beside it (2026-11-24).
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
- [ ] **A table that summarises other filings is older than they are.** An issuer's
      ownership table speaks as of a record date weeks before it is filed; a holder's own
      statement can end after it (Berkshire's 13G/A on Pool closed 2026-03-31, the proxy of
      2026-03-26 still lists 8 %). Before writing a row from the summary, ask whether the
      primary statement for the pair is open or ended after the summary's date — then the
      statement speaks, and the summary must not reopen it. Name its holders strictly
      (exact name, exact EDGAR registrant, never a person minted from the summary's
      spelling): a fuzzy match put "MUFG" on "Morgan Stanley MUFG Securities" (item 86).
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
- [ ] **One holding, two figures: of record versus beneficial.** A source can state the
      same holding in two documents that answer different questions. Musk's Form 4 counts
      what is registered to him (1,123 M Tesla shares, 28.4 % — "controlling" by the 20 %
      line); his 13G/A of the same day counts what he beneficially owns (699.6 M, 19.9 %),
      the 423.7 M restricted award shares disclaimed under an irrevocable proxy. Both are
      faithful; only one is the stake. Decide which document wins AT THE WRITE SITE
      (`sec_writer.stated_by_13dg`: a 13D/G statement is the whole stake, the Form 4
      speaks only for insiders who file none, an exited 13D/G no longer speaks), never
      by the order of the loops — "last writer wins" made him a 28 % controlling holder
      and flipped the figure on every run. And put the same rule where two edges of the pair
      MEET — a merge's fold, a detach's fallback claim — not only where one is written:
      a Form 4 written onto a person's Wikidata twin passed the write-site check (the
      13G sat on the twin's EDGAR node), and the merge's "same source, later date wins"
      kept it (Galperin → MercadoLibre 0.0001 % over 1.7 %, findings item 73, 2026-11-07).
- [ ] **Store the count beside the percentage, and say whose denominator it is.** A stake
      is `shares / shares_outstanding`, and only the count belongs to the holder; the total
      moves with every issue and buy-back. Bevco's last 13D/A (2020) said 5.9 % of AB InBev;
      the same 102,862,718 shares are 5.2 % of the 2026 total. When the same source has a
      newer total for the SAME class, restate older holdings against it and record where it
      came from (`denominator_date`), never across a split (a total that moved more than
      2×), and compare share classes by what they are, not by their wording (ADSs "each
      representing one ordinary share" are the ordinary shares).
      **The count must be the whole holding** before anything divides it again: a filer
      alone holds its sole AND its shared rows (SoftBank's Alibaba stake is 3.8 M sole
      + 627 M through subsidiaries; the sole row alone became 0.02 %) — and never
      MORE than its stated aggregate: Musk's Tesla 13G/A lists the same 699,580,882
      shares as sole AND shared, and the sum stored twice his holding. Row 9 is the
      union of the power rows; a sum above it is the same shares counted twice. Check
      that `shares ÷` its own total gives back the filed percentage, and don't
      recalculate a row where it doesn't.
      **A denominator needs a date, and a count needs its class.** A total that is the
      latest value of a series the issuer stopped keeping is not its current count:
      Berkshire's plain XBRL series ended in 2011 and its last value, 941,481 Class A
      shares, turned Warren Buffett's 12 M Class B count into 1,274 %. Reject a total
      older than ~15 months before the day you divide, read the cover instead, and
      divide a class only by the count of that class — never by another's, never by
      an unclassed total on a multi-class issuer. And take a filing's *last* row per
      security, not its largest value: the rows are in order and each states the
      position after it.
- [ ] **A series can be stopped.** The newest value of a series is not its current value
      until you have checked how old it is. Berkshire's plain `dei:EntityCommonStockSharesOutstanding`
      series ended in April 2011, when the issuer moved to per-class reporting with a
      dimension — which the aggregated XBRL endpoints (companyfacts, companyconcept) drop
      entirely. A fetcher that takes "the latest value" was handing out a fifteen-year-old
      count. Date every value you divide by, refuse one older than the thing it measures
      allows (15 months for a quarterly filer), and read the primary document instead.
- [ ] **A count and its denominator must be of the same unit, and a member can be a
      part, not a class.** A foreign issuer's 20-F cover counts shares; its holders report
      shares, depositary receipts or other bundles, and one Televisa GDS is 585 shares.
      Refusing the 20-F count altogether was safe until foreign issuers' officers began
      filing Form 4 (2026-03-18): Vale's fifteen officers, 81 to 410,827 of 4.27bn common
      shares, then had no size at all and passed every "over 1 %" filter (findings item
      172). Take the count, mark what it counts (`SharesOutstanding.underlying`), and
      divide only a holding whose title names the same thing — never one that names a
      receipt, a certificate or a unit, and never a 13F position. And read the members
      before adding them up: Sony's cover states the ordinary shares and, under
      `dei:AdrMember`, how many of them are held as ADRs. Replay a change to a shared
      denominator against every issuer the database holds, old against new: here it
      showed the three issuers meant to change and a fourth that was not (Constellation
      Brands, whose 25,733 unlettered Class 1 shares would have become "the common
      share").
- [ ] **A count is divided only by a count of the same security — check the title for
      the securities you do NOT count.** The filer's own title says what the row is. One
      that names the preferred share was divided by the common shares, the only count
      read (findings item 180: Petrobras's "Preferred Shares"); where no count of that
      security exists, the row keeps its number and gets no percent.
- [ ] **Do not re-case a name the source already writes properly.** A blanket
      `.title()` meant for EDGAR's old ALL-CAPS names also hit the three in four that
      arrive in ordinary casing ("LLC" → "Llc", "BlackRock" → "Blackrock"), and because
      another path wrote the same node as spelt, one filer had two names and the diff of
      two rebuilds showed its group as gone and new (findings item 182). Normalise only
      what needs it, in one function every path of the source uses.
- [ ] **A register's name for a person is an index entry, not the person's name.** EDGAR
      files people surname first ("ICAHN CARL C"); Form 4 turned that round, the 13D/G
      reader stored it, and 70 of 169 person holders read "Icahn Carl C" (findings item
      184). Look for the document's own spelling first (a cover page, a signature) and
      match it as the same person — same full words, initials that do not contradict —
      before applying a rule. And give every reader of the source the same function: the
      13D/G reader got this one, the Form 3/4 reader kept its own that capitalised every
      word, and 122 people read "Mcallister", "O'toole", "Iii Donald J Umpleby" until the
      two shared it (findings item 186). A shared function still has to fit what it is
      given: the company's casing rule, reused for people, kept "XI" as a numeral and
      "NA" as a legal form — "Jinping XI", "NA Li" (item 223). Feed a reused rule the
      other kind's edge cases before trusting it. And when the fitting function arrives, grep
      for every caller of the old one: two PRs open side by side left a group member marked
      as an individual on the company rule (item 225). Move a record's words, never respell them — the
      record is in ordinary casing more often than not. Replay the rule against every real case and read the list:
      the first replay left "Yang Jerry" as it was, because an unread cover falls
      back to the filer's own name and looked like a confirming spelling.
      And measure each idea before building it: for the co-filers (item 187) the
      signature gave 0 of 28 names and the name list alone was wrong once in four,
      while the record comparison was right 24 times in 25.
      A casing rule for capitals is a guess; make only the guesses the properly written
      sources never contradict, and count them first: "Mc" + capital held in 26 of 26
      names (EDGAR's mixed-case records, Wikidata, signatures) and went in; "Mac" was 13
      "Mackenzie"/"Machado" against one "MacGregor" and stayed out (findings item 222).
      And when a name arrives in capitals, look in the same document for the place that
      writes it properly before reaching for a casing rule: the header's "WILDSTAR
      PARTNERS LLC" stands as "WildStar Partners LLC" on the member's own cover page
      (85 of 108 group members, findings item 188); a rule would have written "Wildstar".
- [ ] **Before a register's name is rearranged, look for what the register itself adds to
      names.** EDGAR tags filer records — "ET AL" for the lead filer of a group, "/NY/",
      "CO/IL", "/ADR" — and a rule that moves the first word to the end moved the tag too:
      'SANDS RICHARD ET AL' became "Richard Et Al Sands" (findings item 189). Search the
      register's whole name list for what is not a name part (426 ET AL records, 21,913
      slashes) and leave a tagged record as written.
- [ ] **When a guard is keyed on HOW a value was read, check the other ways of reading
      it.** The 13F path refused a foreign issuer's share count only when it came from
      the 20-F cover (`underlying`); the same count served by the XBRL concept API passed
      whole, and TSMC's ADS holders were understated five times (findings item 179).
      And sample the real rows before choosing the rule: "every 13F row of an ADR issuer
      is the ADR" was the plan until one of TSMC's eight sampled filers turned out to
      hold the Taiwan share itself — so the rule goes by each row's CUSIP and title.
- [ ] **A conversion factor is a dated fact of its own: find where the issuer states it,
      and expect it to change.** A depositary share stands for N shares, and a holding in
      one divided by a count of the other is wrong by N (findings item 173: Embraer's
      250 ADSs over 722,766,139 shares). The plan named the F-6 as the place to read N;
      fourteen real issuers said otherwise before a line was built on it — the 20-F cover
      states it for twelve, the F-6 for some, TSMC only in the report's body, and
      Embraer's had changed from four to one a month earlier, the new F-6 quoting the
      old ratio in an attached exhibit. So: read the factor where the issuer restates it
      every year, take a registration only when it is the newer word, date each
      statement, and measure a holding with the factor of ITS day. Mark the count by what
      it is (`SharesOutstanding.foreign`) on EVERY path that can deliver it — the fix for
      item 172 marked the cover path, and the same 20-F count arriving through the
      concept API went unmarked. And refuse what is not the same thing in other words:
      a receipt for certificates (Televisa), the preferred programme (Petrobras).
- [ ] **An inline-XBRL figure is scaled.** `ix:nonFraction` shows the number as printed
      and states its power of ten in `scale` (`scale="6"`: millions). Toast's cover
      "514" read as 514 shares made a director 693.77 % of Class A, and the database's
      stake rule then failed the whole company scrape, twice. Multiply by 10^`scale`,
      accept a decimal display ("13.18" billion), and refuse any computed share of a class
      above 100 % as a wrong denominator, not a holding.
- [ ] **A dimensional XBRL fact is three things: a member, a concept and a context.** The
      acquirer's business combinations (`sec-acquisitions`) are tagged as an axis member
      (`goog:WizIncMember`) on a consideration fact whose CONTEXT period is the closing day —
      the date is never a fact of its own, so read the context, and only a one-day period
      (`instant`, or `startDate = endDate`) is a date. The member's QName is not a name
      (read the labels — `MetaLinks.json` sits beside EVERY inline filing; the `_lab.xml`
      linkbase only beside Workiva-filed ones, Donnelley keeps it in the zip; strip
      "[Member]" and a trailing *Acquisition*; unescape entities) and not stable across
      filings (`IntersectMember` becomes `IntersectAcquisitionMember` a quarter later) —
      dedupe by the name. A member is not always one company: a basket ("A Company And B
      Company", a comma list), an aggregate ("Other Acquisitions"), or assets ("Fiber-To-
      The-Home") — rules in `sec_acquisitions.clean_label`, found by sweeping all 144 dev
      filers, not by reading one. The concept decides what happened: a consideration
      *transferred* closed; an agreed or *expected* price (`PaymentsToAcquireBusinessesGross`,
      `…PriceOfAcquisitionExpected`) is still pending — Alphabet's FY2025 10-K tagged Wiz a
      year before it closed. A context with a second axis is a breakdown of the deal, not the
      deal. And none of this reaches the aggregated endpoints (companyfacts, frames) — read
      the instance document.
- [ ] **A form's second table can hold real shares.** A Form 4's derivative table is where
      options, units, rights and notes live — and also where a convertible class of common
      stock is reported (Berkshire's Class A, convertible into B, so Buffett's 188,290 A
      shares sit in Table II). Read it for plain common-stock titles and skip the rest; do
      not let the table's name decide what a row is.
- [ ] **A plausibility bound at the writer.** A stake above 100 %, or a count above the
      denominator it was divided by, is a parser error, not a fact: refuse the row, log it
      with the source URL, and count such refusals in the quality report. The 1,274 %
      stake above was stored without complaint and found by a reader's eye months later.
      (Not yet implemented in `sec_writer` as of 2026-10-10 — the item stands as the rule
      for every writer, and as the open task. Implemented for GLEIF's stated shares on
      2026-10-13: `gleif_rr._stake` refuses a figure outside (0, 100] — 284 of 49,527 on
      the golden copy — and the import counts them `implausible`.)
- [ ] **Registration and headquarters are different facts.** `country`/`address` is where
      a company is registered, `hq_*` where it is run. Never coalesce them — the map's
      Registered/Headquarters switch exists precisely because they differ. And never
      COPY one into the other to give a pin something to draw: both Companies House
      importers wrote the registered office under `hq_*` until 2026-10-18 (there was no
      registered pin yet), which captioned an accountant's or agent's door "Headquarters"
      and overwrote the headquarters GLEIF had put on a merged node. A source that states
      only one of the two places leaves the other empty; "we do not know" is a fact too.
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
- [ ] **A name match cannot tell a group from its member; the graph can.** "America Movil"
      opened América Móvil B.V. (its legal form stripped, the name equalled the query) above
      AMERICA MOVIL SAB DE CV, which owns it; "Gazprom" opened Gazprom Neft above PJSC Gazprom,
      whose register names are Cyrillic but for one with the legal form in front; "Investor AB"
      a holding subsidiary, because GLEIF spells "Aktiebolag" out. A candidate that owns another
      candidate as a subsidiary (RR, Exhibit 21, a majority — never a stake) and matches the
      query goes first — but a subsidiary that bears the query's own name keeps its place, or
      "Heineken International" and "T. Rowe Price Associates" open the group they belong to
      (guard of all 214 targets, 2026-11-08; findings item 76).
- [ ] **A rule that reads the graph does not see the rows of its own batch — check the plan
      against itself.** The securities bridge refused an LEI whose node carried another CIK,
      but planned every node first and wrote afterwards: two filers mapping to one LEI were
      both "an LEI no node holds", both stamped, and folded into one company whose name and
      CIK depended on the order (findings item 175: Utah Medical Products became "Orion Group
      Holdings" between two rebuilds). Group the plan by the id it hands out, and ask the
      graph again at the write.
- [ ] **A replay of a fix calls the function the writer calls, from the writer's own
      entry point.** Item 188's guard cased group members by calling the casing helper on
      the raw block and reported ten names left surname first; the reader turns the order
      in a step before it (`_member_name`), and seven of the ten were right all along
      (findings item 226: three, the blocks without a CIK). And where a rule lacks its
      usual evidence, test the substitute on the cases that HAVE the evidence first: the
      name-list rule for blocks without a CIK was run on the 151 blocks whose record is
      known before it was trusted on the 58 without.
- [ ] **A function shared by two node types reads each type's own property.** `/search`'s
      ranking read `name` and `name_normalized`; a Person has `full_name` and no normalised
      form, so every person scored zero on the name and was ordered by aliases — "John Kent
      Walker" came 16th for his own name (findings item 230). One caller had wrapped the node
      (`{**row, "name": full_name}`) and the other had not: the wrapper hid the defect where
      it was tested. Put the type's difference inside the shared function, and test a new
      node type through every caller — searched by its own name, it must come first.
- [ ] **A new register of people brings namesakes no existing fact can join — say where
      they wait.** Companies House officers (2026-11-24) carry a birth month and no SEC
      number, EDGAR insiders the reverse: the same director at a listed company and at the
      group's UK subsidiary became two persons with nothing but the name between them
      (findings item 231: four pairs on dev). Before the source ships, scan for the pairs
      it creates against each existing source, and decide what they are: merged on a fact
      both sources state, or — as here — raised on the review list by a hint
      (`person_evidence.SAME_GROUP`) that merges nobody.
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
- [ ] **A coded field may be written out in words on older documents — read both before a
      fallback guesses.** The 13D/G cover's "type of reporting person" is a code (IA, CO, IN)
      on most filings and the code's meaning ("Investment Adviser") on some; the reader knew
      codes only, returned "unknown", and the name heuristic typed "Creative Planning" as a
      person (findings item 177). Replay the reader over the stored documents and count the
      "unknown" answers: each is a guess made further down.
- [ ] **A label on a form has the form's own notes beside it — read the value past them, and
      take the code list from the instructions, not from the filings seen so far.** "Type of
      Reporting Person (See Instructions) CO": the reader allowed no letters between label and
      code and knew 13 of the 16 codes, so a third of dev's cover-read 13D/Gs had no type and
      five companies of two to four capitalised words became people (findings item 185).
      And when one part of a submission names a party without saying what it is (the header's
      GROUP MEMBERS), look for the part that does (that party's own cover page) before the
      name's shape decides — matched on the same words, never on the nearest.
- [ ] **A contradiction means "not this node" — say how the node was found before refusing.**
      A node the item's own ids found and whose register id disagrees is a refusal. A node
      found by the name alone is only one company of that name: J.P. Morgan Securities LLC
      and PLC both key "jp morgan securities", the first item's LEI wrote its GLEIF node,
      the second item found that node by name, its LEI disagreed, and nothing was written —
      which of the two existed depended on the order of the subsidiary list (findings
      item 30, 2026-11-01). Set the name hit aside and let the item's ids go to their
      register (and keep the refusal when none knows them — no twin of the name); the name checks on what the register writes (`register_pointer.stale`)
      still refuse an item whose ids are an old parent's (BlackRock).
- [ ] **A name hit that holds another register id is unconfirmed, not agreed — ask the
      register before writing onto it.** "No contradiction" is not "the same company": an
      item that states only an LEI cannot contradict a filer that holds only a CIK. Liberty
      Media's item (the Nevada company's LEI) took the Delaware filer of the same name that a
      Berkshire 13G had written first, and GLEIF, asked afterwards, refused the join and wrote
      its own node without the item (findings item 50, 2026-11-04). Ask the item's register
      first, with the name's node as its candidate, and let its answer pick the node — then
      the order of the writes no longer decides.
- [ ] **A knowledge base's alias is not the register's name — a node that bears the name
      beats a node that merely lists it.** Wikidata's one item for T. Rowe Price carries
      "T. Rowe Price Associates, Inc." as an alias and points at the GROUP's CIK, while the
      adviser of that name is a filer of its own (CIK 80255, the 13G/13F filer, a Maryland
      subsidiary on the Group's Exhibit 21). The resolver ranked both exact and let the
      item id decide, so the scrape list's "T. Rowe Price Associates, Inc." meant the
      Group whenever Wikidata had answered and the adviser when it had not (findings item
      54, 2026-11-05). Rank the node's own name and the register's other names above an
      alias (`routers/search._rank`); an alias still finds the node when no node bears
      the name. When a knowledge base conflates two legal entities, name BOTH in the
      scrape list, each by the name its register uses.
- [ ] **A capped sample churns at its boundary — record what selected an edge, so a diff can
      tell drift from loss.** The 13F run reads every graph-known filer and the 100 best-ranked
      others; the hundredth changes as filings arrive, and a rebuild diff that sees only an
      edge gone with its node reads it as a loss. Dixon Financial sat at rank 100 of 100 and
      came and went across three rebuilds (findings item 51, 2026-11-04). The snapshot now
      carries each edge's `filing_type`, and the diff lists a 13F edge that came or went with
      its filer node apart, as expected churn — while a 13F edge lost by a filer the graph
      keeps stays a finding (item 40). And the figures a run reports describe the whole run:
      the 13F ingest searches twice when it learns a CUSIP, and reported the first search's
      filing total (8,283 for Berkshire on a fresh database) while the second had 8,459 — a
      verify compared the wrong number for a day (findings item 57, 2026-11-06).
- [ ] **A merge is an id-learning path: re-key the survivor.** Every place a node gains a
      hard id must end with `node_ids.key_on_learning` — the writers' COALESCE stamps do, the
      entity merge does, the person merge did not: a `wd:` person that absorbed its `sec:`
      twin kept `wd:` with the CIK on it, while the same person met under EDGAR's own
      spelling was re-keyed to `sec:` — the id depended on how two sources spelled a name
      (findings item 39, 2026-11-04). Return the id the node lives under, and let the caller
      continue with it (a group's next merge, the endpoint's answer).
- [ ] **A cap shared across queries is spent by the first — measure what each query adds
      before claiming the list covers "whole classes of filers".** The 13F sweep's 2,500
      across [class-A CUSIP, class-B CUSIP, name] is 2,466 class-A for Berkshire; the other
      two add nothing to the pool, and no holder is lost only because the known filers are
      asked by CIK per query and the non-known sample is first-seen order anyway. Say which
      query the sample comes from, and read a skipped query's total so the reported count is
      not the first query's (findings item 53, 2026-11-04).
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
- [ ] **A filing rule has a date — read silence by the rule in force after the filing.**
      How long a statement speaks for a holding follows from when the next one is
      due, and that changed: a 13G was restated every February until 2024, and since
      the SEC's 2024 rules only after a quarter with a material change. A window
      fixed to the old cadence dimmed 126 dev holdings filed since 2024 whose silence
      meant "no material change" (findings item 33). Date the rule and test both sides
      of the change.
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
      it keyed on "a 13D shortly before" (findings item 99).
- [ ] **A list that names every holder above a threshold is evidence of who is not one —
      match generously, and through the statement's own group.** A proxy's 5 % table
      ends a 13D/G whose holder it no longer lists, but it names a group by its
      controlling person ("Warren E. Buffett and affiliated entities" for Berkshire's
      13G on Occidental): look for the holder under every reporting person its
      statement names, and its parents. A role is not a group — Malone chairs Qurate,
      and his own row would have kept Qurate's old Liberty 13D on Sirius XM open. A
      wrong match keeps a statement open; a missed one ends a true holding (findings
      item 99).
- [ ] **Read the form's own "last report" box, not a threshold on the number.** A 13G
      below 5 % ticks Item 5 and stops filing: a statement that ends the reporting,
      not the holding. Only a 0 % was read as an end, so 578 dev holdings under 5 %
      stood as current (findings item 35). Keep such a holding, dimmed with its own
      reason; decide by the box (XML field, the cover's mark, the sentence), never by
      the stored percentage — re-divided by a newer share count, it is not the filing's.
- [ ] **A newer statement can come from another filer of the same group.** Supersede by
      corporate group, not only by filer id: a parent holding company reports its
      subsidiaries' shares, and after BlackRock's 2024 reorganisation the new parent's
      13G stood beside the old parent's on 32 companies — read as one stake twice
      (findings item 34, 2026-11-01). Tie the two through a stated control link
      (Exhibit 21, GLEIF), never a name, and keep a subsidiary's own later filing.
- [ ] **A joint statement is one statement, whichever co-filer's id it is filed under.**
      Deduplicate a holder by the co-filers the newer document names, not only by the
      id the source filed it under — never by the newer filer's own name, which under
      another id is another entity (BlackRock's old and new parent, 33 issuers in the
      guard): Berkshire's 13G/As on Sirius XM name the same
      eleven reporting persons, EDGAR filed one under Buffett's CIK and the next under
      Berkshire's, and the older one read as a second holder of the same shares
      (Berkshire 37.1 % and Buffett 34.6 %, findings item 93, 2026-11-10). Here the
      name IS the source's statement (the newer document lists the older filer) and
      the 13G's person blocks carry no id; only passive co-filers count — a 13D
      group's members each report shares of their own.
- [ ] **A name has a time span — compare against the names in force on the day.**
      Store a register's former names with the day each ended (`app.former_names`) and
      let every lookup and every name check read them: an alias or a filing's spelling
      is not the company's name today. BlackRock's pre-2024 filer kept "BlackRock, Inc."
      (an old 13G spelling, a Wikidata alias) beside its current "BlackRock Finance,
      Inc.", tied with the company that bears the name now, and won on Wikidata's item
      id — whose CIK and LEI were the old filer's, so the id rule saw no contradiction
      (2026-10-29b rebuild). A record keyed under an old spelling gets the register's
      current name and its dated former names (`graph_writer._filer_as_registered`); a
      knowledge-base item naming a node only by an ended name is refused
      (`register_pointer.stale`). A dated record beats an undated alias of the same key.
      But an ended name alone does not say the item has moved on — ask the register
      whether ANOTHER registrant bears that name now (`register_pointer.moved_on`:
      EDGAR's "BlackRock, Inc." is CIK 0002012383, not the old filer's). A plain rename
      keeps the item: EDGAR renamed CIK 0000038777 FRANKLIN TEMPLETON INC on 2026-08-14,
      GLEIF's record likewise, and the item (alias "Franklin Resources", that CIK, that
      LEI) was refused as stale — with Wellington's, Mesa Air Group's (now REPUBLIC
      AIRWAYS HOLDINGS INC., the same CIK) and Televisa's — once the registers ran
      before the knowledge bases and the filer node existed first. Hold the registrant
      found to the exact name (`mapper.name_key`): EDGAR's similarity pass hands
      "Franklin Resources" a Canadian subsidiary (findings item 66, 2026-11-06 rebuild).
- [ ] **`aliases` is a bag of other names, not the entity's own names.** It merges what
      every source calls the node — EDGAR's former names of the same CIK, but also
      Wikidata's aliases, which can name ANOTHER legal entity: the item for T. Rowe Price
      lists "T. Rowe Price Associates, Inc." (the adviser, its own CIK) as an alias of the
      Group. A rule that asks whether a name IS the entity (the Exhibit 21 own-row rule,
      `sec_ex21.own_names`) reads the node's name, the register's `other_names` and the
      dated `former_names` of its own ids — never `aliases`; with the bag in the set the
      adviser's row read as the Group's own and two rebuilds wrote 34 of 35 rows
      (findings item 58, 2026-11-05). And compare names word-order insensitively where a
      source re-orders them: EDGAR conforms a filer named after a person surname first
      ("PRICE T ROWE GROUP INC"), which hid the gap — the alias carried the natural
      spelling. Search may read the bag; identity may not. The same order rule belongs in
      every name lookup a source re-orders for: the tickers file keyed 'price t rowe group'
      and the query 't rowe price group' met neither its exact nor its prefix match, and
      the similarity (0.29) would have refused the only right answer — the lookup now takes
      the same words in another order, three words or more (findings item 59, 2026-11-06).
      And a source's name field may hold TWO names: the tickers file's "PETROBRAS -
      PETROLEO BRASILEIRO SA" (trade name, dash, legal name) scored 0.45 against the target
      "Petrobras", so the similarity hold refused the right entry and the next, looser
      lookup gave a former subsidiary of the same prefix (Petrobras Argentina, 0.64). A
      similarity hold compares against each name the field carries; and when a strict
      lookup refuses, check what the fallback takes instead (findings item 136, 2026-11-22).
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
- [ ] **Keep the finest grain the source states — do not collapse it to the country.**
      Exhibit 21 states "Florida, USA"; storing only `country: US` threw Florida away, and
      a subsidiary's panel showed "United States" with no real location (the reported bug).
      Map to BOTH `country` and `jurisdiction_code` (ISO 3166-2, e.g. `US-FL`) so the panel
      can show "Registered in: Florida". The UI only names some families (US/CA/GB/AE/KN),
      so emit codes for those; elsewhere a region is administrative, not a domicile choice.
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
- [ ] **Keep values as the source gave them.** Do not strip a legitimate `C/O …` line or
      "normalise" a name to make a downstream tool happy — fix the tool-facing side. A
      stored value that no source ever said is a lie the graph cannot walk back.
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
- [ ] **Dates carry their real precision.** UK PSC publishes month and year only; storing
      a fabricated day makes two different people look like the same one.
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
      the dedup (the post-load item in section 7). Until 2026-10-27 no chain did, and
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
- [ ] **A placeholder in a field is not a value.** Form 4's title box says "See Remarks"
      when the title is in the remarks box; five dev seats carried the placeholder as
      their role until 2026-10-25 (`sec_insiders._officer_role` now reads the remarks — only
      when they read as a title, since a sentence there can describe a post at another
      company — and falls back to "Officer" rather than ever storing the pointer). Look for the
      source's own "see elsewhere" / "not applicable" / "other" tokens before storing
      a free-text field as a fact.
- [ ] **If the source's records are filings, stamp `filing_type`** ("13G/A", "13F", "RR",
      "PSC") — the source names the register, this names the *rulebook* the fact lives
      under, which is what a reader needs to judge it.
- [ ] **A field one schema names, grep every schema's spelling of it — and keep it on every
      path that reads the document.** The issuer's CUSIP is on every 13D/G cover; the
      reader asked `issuerCusipNumber` and `issuerCusip` (13G), never 13D's `issuerCUSIP`
      (Berkshire Hathaway's 13D/A of 2025), never the older text covers, and only the issuer's
      own scrape kept it — a filer's scrape of the companies it holds dropped it. 75 of dev's
      1,117 13D/G subjects carried one, and the securities bridge reads nothing else
      (findings item 71, 2026-11-07). An identifier with a check digit is taken only when
      the digit is right. And look for the identifier in the filings ABOUT the company that
      someone else files: a foreign issuer files no 13D/G cover about itself, but its ADR
      depositary's Form F-6 states the ADS CUSIP — in an exhibit, under the issuer's CIK,
      beside a blank "CUSIP NUMBER: ____" template in the same document (Nestlé, findings
      item 72, 2026-11-07). Read the full submission text, take only a check-digit-valid code
      after the label, and read newest first: the newest statement is the programme in force.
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
- [ ] **Display-only extras follow the established conventions.** A website goes through
      `normalize_url` (http(s) only, reject rather than repair — the value becomes an
      `<a href>`); an image becomes a direct `upload.wikimedia.org` thumb via
      `commons_thumb_url` (never `Special:FilePath` — its redirect broke every logo on
      mobile); both are fill-if-missing across sources and never search tokens. And check
      multi-valuedness before assuming: "the official website" was 100+ regional
      storefronts on Wikidata, and "the logo" was four.
- [ ] **Decide `kind` and `depth_aware`.** `instant` = query-driven, runs on a user's
      click; `bulk` = a whole dataset on a schedule. Only `depth_aware` sources re-run on
      the depth-2 pass.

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
- [ ] **A dry run writes nothing — not a run-log row, not a catalogue node.** The first
      `ch-officers --dry-run` wrote a `ScrapeRun` row to the shared database through
      `record_run`, and asking whether the source is switched on (`get_source_enabled`)
      MERGEs every catalogue `Source` node. Test a dry run with every writer patched to
      fail (`side_effect=AssertionError`), the run log and the catalogue among them.
- [ ] **A list field in the graph may be one joined text in the source — count the values
      before mapping them.** Companies House states an officer's two nationalities as one
      text, "British,American" (33 of dev's 1,105 serving officers), and the demonym table
      knows neither half of it joined: the PSC mapping would have stored the text whole,
      beside `GB` and `US`. Split on the source's separator, map each part as the other
      sources do, drop a repeat ("British,English" is `GB` once), and write no field —
      never an empty list — for a person without one.
- [ ] **Read the real spellings of a text field before writing its parser — all of them,
      counted.** The officer-name reader cut a title in FRONT of the forenames ("SMITH, Dr
      John"), a form that occurs once in 8,746 names; the register writes it BEHIND, after
      a second comma ("MERRICK, Julie, Dr"), 524 times, and 56 people were stored as
      "Julie, Dr Merrick" (findings item 120, 2026-11-14). Dump the field for the whole
      import, count its shapes (here: by the number of commas, then by the last part), and
      test with the commonest of each. Where the source also offers the field in parts,
      ask for the parts where the text is ambiguous, and keep the text's reading as the
      fallback — tried once more before falling back. And let a re-run correct what an
      earlier run of the same source wrote: a name set only on creation stays wrong.

## 3. Identity and duplicates

This is where a new source does the most damage, because a wrong merge is much harder to
undo than a missing one. See [`deduplication.md`](deduplication.md) for the model.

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
- [ ] **Match on a hard identifier when the source has one.** Shared LEI/CIK/CH number is
      proof; a shared name is a hint.
- [ ] **A hard id is one party, of one vertex type.** Give an id only to the name it was
      stated for: a filing's own CIK on another co-filer's name made Buffett a Person
      carrying Berkshire's CIK. Decide human or company before touching the name (Form 4
      "EMBRAER S.A." turned around as 'LAST FIRST' lost its suffix and became a Person),
      treat a code that allows both (13D/G `HC`) as unknown rather than as a company, and
      when a CIK already sits on a Person never mint an Entity with it, or the reverse —
      `sec:0001228922` was both (findings item 21, 2026-10-31).
- [ ] **A name is replaced by credibility, never by arrival order.** Write `name_credibility`
      with the name, and let an existing node take the incoming name only when the source
      is at least as credible AND the name is the source's own for that id (EDGAR's name for
      the CIK, the register's for its number) — not the spelling another filing uses for
      someone else. The SEC writer kept whatever name it found, so 23 filers showed the
      Wikidata label of whichever source ran first (2026-10-27 rebuild). Keep the replaced
      name as an alias.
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
- [ ] **Before re-dividing a count by another total, ask what the count's own total held.** A
      percent "of the class" may count what the filer alone can still acquire, in the count and
      in the total (Rule 13d-3(d)(1)): NGP's 38.7 % of Infinity Natural Resources is 9,631,441
      exchangeable units over the Class A shares plus those units. Divided by a newer Class A
      count it read 51.3 % (findings item 169). Read the statement's own explanation of its
      percent — the words, or the arithmetic (count ÷ (total + count)) — and leave such a stake
      as filed; keep its total away from other holders' counts.
- [ ] **A sum adds only what still stands.** A total over a company's holders leaves out the
      holdings marked stale — listed, dimmed, not added: their percent is the last one stated,
      years old for some. Dick's Sporting Goods read 114.4 % with Wells Fargo's 4.87 % of 2013
      and seven more beside 89.4 % of current statements (findings item 171). What is LEFT
      (the free float) is the other way round: computed after every holder known, confirmed or
      not. Replay a change to a sum over every company of the dev database, old against new.
- [ ] **A model reads only behind a check, a minimum and a store.** When a language model
      reads a source (the proxy footnotes, `proxy_footnotes.py`): it proposes and code checks —
      a verbatim quote from the right part of the document, names that exist — and it never
      writes a node, a number or an edge; every answer records its model and prompt version and
      is used only from a model at least the configured minimum; answers are stored outside the
      database, by document, so a rebuild repeats nothing and costs nothing; the raw text is
      stored for every document, asked about or not; the model is called by a manual command,
      never by a scrape, and every request passes a budget first — sent only when its worst
      case (the text, plus the longest answer allowed) fits what is left of the run and of the
      month, counted from what the API reports, also for an answer that is thrown away (the
      SDK helper that validates the answer raised on a cut-off one and lost its token count).
      What its answers change is put on the data as a mark with its evidence (the quote, the
      grade, the model, the document) and taken off when no longer true — the value itself stays
      as filed — and the names it speaks of become nodes by a strict match only, never by the
      generous one a harmless decision uses elsewhere.
      Measure it on real documents twice before trusting it: one model
      missed a fifth of the relations and quoted table rows as evidence.
      And give the check a NUMBER to hold the words against wherever the source has one. Read
      over several holders' own statements (findings item 170, `statement_overlaps.py`), a
      model called the Control Trust's 17.7 bn América Móvil shares wholly counted in a son's
      2.3 bn — on a true sentence ("may be deemed to share beneficial ownership of all Series B
      Shares held by the Control Trust"), quoted word for word. The share counts dropped it:
      "wholly inside" needs the outer holder to report at least as many shares and to name the
      inner holder's count. A second reader that writes the same mark says so on the mark
      (`counted_in_read_from`), and each clears only its own: the table pass took every mark
      off an issuer's edges that its table did not want. Send no more of a document than the
      question needs — a Form 3 carries a home address.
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
      (`runner_sec.rerun_for_new_seats`; the run log says `new_seats`; findings item 67). An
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
- [ ] **A name-only row meets a node by every name its register gives it — never by a
      label someone else gave it.** A register's other current names (GLEIF's transliterations,
      alternative-language legal names) are the entity's own, with the legal form kept; a
      filer EDGAR conforms surname first bears its name in another word order. A node's
      `aliases` mix a knowledge base's labels and other filers' spellings, which name brands
      and relatives: on dev "MESA AIRLINES INC" sits on Republic Airways Holdings' node and
      "T. Rowe Price Associates, Inc." on the Group's as on the adviser's, so an alias match
      would have joined a subsidiary to its parent. The writer read `name` and
      `name_normalized` only while the GLEIF→filer join read the other names too, and eight
      Exhibit 21 rows were uuid twins of the register's node (findings item 62, 2026-11-06).
      Probe a new match rule against every name-only node in the database before trusting it.
- [ ] **A name in a filing is the name its filer had then.** A writer that joins an id to
      a node by name must check the id's register name **now**: BlackRock's pre-2024 13G
      filings name "BlackRock Inc." under the old parent's CIK, and the GLEIF node of the
      2024 parent took that CIK (2026-10-29). Compare on words, not on a similarity score
      (`graph_writer._name_key`), never overwrite an id the node already carries, and
      apply the same check to every fallback match (a name prefix took Tencent Music's CIK
      onto "Tencent").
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
- [ ] **A name-only row does not override a register-identified company's legal form.** The
      matching key strips legal forms so that two spellings of one subsidiary meet — and so
      "Flex Co., Ltd." (VIAVI's Chinese subsidiary) met FLEX LTD., the Singapore group with
      its own CIK, and "Advanced Micro Devices GmbH" landed on AMD itself (findings items 87
      and 83, 2026-11-09). A node that carries a hard id is a known company: when the row
      states a form and the node's names all state one, and none agrees, the row is another
      company and gets its own node. Keep the lenient match for rows without a form and for
      nodes without a hard id; measure the change over every filer's list before merging
      (the guard: old rule vs new over all Exhibit 21 rows, read-only).
- [ ] **A name cell holds more than the name: lift the notes off before matching.** Filers write
      former names, trade names, their own shorthand, stake notes and tax ids into the name
      cell — 1,500 of 208,442 Exhibit 21 rows (findings item 80, 2026-11-11). Left in, the
      note becomes part of the stored name, the name key and every later match ("Audios
      Ventures Inc. (dba Simplecast)"). Measure the shapes over the population, give each a
      home (former name, alias, stake, parent) or drop it, and keep quotes that ARE the name
      ('UAB “1stdibs.com Lithuania”'). A place in the name cell is a place too: "Quaker
      Chemical Corporation (DE)" under "United States" is the Delaware company, and its
      sibling "(PA)" the filer itself (findings item 112, 2026-11-12) — and once the place is
      lifted, the key that keeps one entry per row and the resolver's namesake tiers must
      weigh the state as they weigh the country, or the two rows fold into one and the row
      lands on the filer.
- [ ] **A lookup by name answers with the company the name names, or with nothing.** A
      query written with its legal form is a whole legal name: a node whose name holds a word
      more, or ends in another form, is another company — however many of the query's words
      it carries. "Citadel Securities Llc" took Citadel Securities GP LLC while the LLC's own
      node was not there yet, and the scrape read the GP's CIK (findings item 104,
      2026-11-11). Test a resolver change with each target's own node hidden: that is the
      moment a loose rule hands over a neighbour (35 subsidiaries and siblings on dev).
- [ ] **A place has a date: take the filer's newest statement of it, in its own context.** The
      annual report is a year's snapshot — Liberty Media became a Nevada company three months
      after its 10-K said Delaware, and the join with GLEIF (Nevada) was refused; its 10-Q
      and 8-Ks said Nevada (findings item 23, 2026-10-31). A joint filing carries one cover
      per registrant: pick the one tagged with the filer's id, not the first.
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
- [ ] **A merge's survivor and the id it ends up with are two choices.** The survivor is
      the most credible name (the PSC's 97 against GLEIF's 92), but its id must be the
      best hard id the pair holds (`node_ids._RANK`: LEI, then CIK, then QID). Berkshire,
      Alphabet and SoftBank kept their PSC appointment's `chpsc:` id after the PSC/GLEIF
      join (rebuild 10-31b, findings item 26). The GLEIF delta updates `lei:` ids only, so it
      never refreshed them, and a full GLEIF import twins them. Treat an importer's id as a register key only if it
      keys the entity itself: `gb-coh:` does, while a corporate PSC's id keys its
      appointment and ranks with a uuid. Seed a test with the credibilities the sources
      really stamp: the IT gave the PSC 80, so the GLEIF node won and the bug never ran.
- [ ] **When no document settles it, ask the registers — at the record's own date.** Two
      registers describe one legal entity when the legal name (form kept), the place of
      registration and, for a weak record, the address or a subsidiary agree — compared on
      the day the record was last true, not today: a lapsed LEI's data is a snapshot
      (NYT's of 2021). A parent link in force vetoes (Domino's LLC under the Inc.). Run the
      rule in every writer where the pair can meet, or the write order decides
      (`legal_identity`, 2026-10-30).
- [ ] **Survey a source's decorations before writing the rule that strips them.** EDGAR's
      tag after a name takes eight shapes on 52 dev names ("/DE/", "CO/MN", "/NY", "/E9/",
      "/London/", "/ CAN", "Co/The", "\\"), and three keys had grown three rules, each
      catching some (2026-10-30). Query the real names first, make the result the test
      table, and give every key the one helper (`mapper.strip_edgar_tag`).
- [ ] **A similarity score cannot tell a sponsor from its vehicle.** "Baillie Gifford & Co"
      and "BAILLIE GIFFORD FUNDS" score 0.84, and the manager took the funds' CIK. When the
      extra words in a candidate's name make it another kind of entity (a fund, a trust, a
      finance subsidiary), reject it on the words, not on a higher threshold — a threshold
      high enough to drop "Funds" also drops "Goldman Sachs" → "GOLDMAN SACHS GROUP".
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
- [ ] **A former name comes with its date, if the source has one.** Registers record renames
      dated (Companies House `PreviousName_n.CONDATE`, EDGAR `formerNames[].to`); keep the
      date as an `app.former_names` entry (`"NAME|YYYY-MM-DD"`, the last day the old name
      applied) in `former_names` beside the plain name in `aliases`, so the timeline can
      say "Renamed" under the right year. Companies House dropped its dates for a year
      before anyone asked why the register showed a name the graph did not. A source
      that knows the name but not the date stores it undated — never invents a date.
      **Read the source's own type for each other name** before treating it as current:
      GLEIF types every one, and 306 of 538 on dev were PREVIOUS_LEGAL_NAME, read as
      names in force until 2026-10-30 (findings item 16a). Date only what the source
      ties together: GLEIF's name-change event dates the previous name only when there
      is one, since it lists several in no fixed order.
- [ ] **A record's `name` may be a display string — read the parts when the source has
      them.** Companies House prints an individual PSC's `name` as title + forenames +
      surname ("Mr Michael Charles Saunders") and puts the parts in `name_elements`;
      taking `name` made `first_name = "Mr"` for 90 % of 2.78M people, so the dedup's
      name tokens never matched a Wikidata or SEC twin — for a year. Build a person from
      forename / middle / surname (`companies_house_psc._person_name`), keep honorifics
      out, and count the display strings that start with a title before trusting one.
      And read every value a `natures_of_control`-style vocabulary can take over the
      whole file: the overseas-entity register's `more-than-25-percent` has no band, and
      an LLP's `right-to-share-surplus-assets` is its shares — both read as "no stake".
- [ ] **Use the existing writers** — `_upsert_entity_by_name`, `_upsert_person_by_name`,
      `resolve_entity_id`. They already implement match-by-id-then-name-then-normalised,
      and the credibility rule that stops a weak source renaming a company.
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
- [ ] **A code field never carries words.** `country` (and every other ISO-coded
      field) holds the code or nothing; a filer's text that resolves to no code is kept
      as written in a field of its own (`country_registered` for PSCs). "Not
      Specified/Other" sat in `country` on 271 of 3M PSC records, where a country filter
      found nothing and a flag drew nonsense.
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
- [ ] **Structured "person" fields still carry companies.** Form D's relatedPersonInfo
      has firstName/lastName — and fund filings put their GP LLC in them, with a literal
      `N/A` first name. Field structure is not a person guarantee: strip the filler,
      then apply the entity-suffix veto before minting anyone.
- [ ] **One document can describe several people.** A joint SC 13D/G has one cover
      page per reporting person, back to back; a parser that takes the first match
      reads the first person's type and stake for whoever the filer of record is
      (Cia. Bozano, a company, became a Person owning Júlio Bozano's 10.4%). Cut the
      document to the filer's own section before reading per-person fields
      (`_cover_page_for`), and keep the veto list's legal forms international —
      `Cia.`/`Companhia`/`Ltda`/`S/A` were missing.
      Then check what the cut returns over a few hundred real documents, not only the
      one that taught you: a cut that finds nothing falls back to the whole document,
      quietly, the very case it was written for. The name cut stopped at the I.R.S.
      line that most pre-2015 covers put BEFORE the name, so 102 of dev's joint
      filings had no page recognised and were read with page one's numbers (findings
      item 190).
- [ ] **Booleans come in more than one spelling.** EDGAR's Form 3/4 relationship flags
      are `1` in older filings and `true` in newer ones; reading only `1` silently dropped
      Apple's new CEO. Accept every spelling the source has ever used, and test with a
      real recent document, not one written from the schema.
- [ ] **A source that never states an ending still needs one.** Insiders file nothing when
      they leave, so a roles list only grows. Close seats only from an explicit statement
      (a "Former …" Form 4, an 8-K Item 5.02 naming a person we already list) — never from
      silence, and never by minting the person the statement names.
- [ ] **A stated ending is history, also on a database built after it.** A writer that only
      closes what it already holds makes the graph depend on WHEN it was built: Verra Mobility's
      CFO filed "Former Chief Financial Officer" the day before a rebuild — the old database kept
      him with a closed seat, the new one never showed him. Where the source states the seat and
      its end (the person's own Form 3/4), write the seat closed (findings item 74, 2026-11-07).
- [ ] **Classify people with `is_person_name`** and know it is a heuristic. Registers list
      corporate nominees as officers, and `is_nominee` marks holders of record who are not
      beneficial owners.

## 4. Provenance, freshness, and the country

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
- [ ] **Share the pair's edge; never look up only your own.** Find the pair's active
      OWNS edge whoever drew it, and apply `app/scraper/owns_merge.py`: take the answer
      over only when you `outrank` its holder, combine `since`, keep the other source's
      structure, and never close or reopen an edge another source holds. Matching
      "my own edge" (by `source_id`, a marker, a record link) drew a second edge
      beside every pair another source had — 129 on dev, each deleted by the next
      dedup and redrawn by the next scrape.
- [ ] **A printed page is not a table.** A filing tool splits one list into one
      HTML table per page, and only the first carries the header row — Chubb's
      ownership column was silently lost on ten of eleven pages. Carry a header
      over to the header-less tables that follow it, and keep a content check so
      a different table does not inherit it. A header word inside a value
      ("United States" contains "state", "ERICO Global Company" contains
      "Company") is not a header: a cell that maps to a place is data.
- [ ] **A continued page can shift its columns.** The header-less tables that
      follow the first page need not keep its cell positions: Western Union's
      second page dropped the spacer columns, so the carried header read the name
      cell as the jurisdiction and 58 of 102 rows were lost. Read a continued
      table both ways — by cell index and by the header's column grid — keep
      whichever reads more places, and let a tie keep the index.
- [ ] **A header cell may cover more than the value it names.** Quaker Houghton's
      "Name" spans a cell of footnote marks ("*", "+*") and the name cell; the first
      filled cell under the span was the mark, and the list read as empty (findings
      item 106). Under a spanning header, skip the cells that only number, bullet or
      footnote a row, and check a parse that returns nothing against the rows the
      document plainly holds.
- [ ] **Layout is data only when it is unambiguous.** Exhibit 21 filers draw the
      group tree by indentation or "Subsidiaries of X" headings — and the same
      signals appear where there is no tree (a uniform hanging indent, a page
      heading repeated on every page, a heading naming the filer). Read a tree
      only under strict acceptance rules with a flat fallback, stamp the basis on
      what you inferred (`structure_basis`), and test on a real sample: 62 exhibits
      found every shape above.
- [ ] **Match a name as strictly as its writer was careless.** A heading
      ("subsidiaries of WISeKey") and a parent column ("Seaspan Holdco III") come
      from the same filer with different care: a loose match on headings made the
      row "WISeKey SA" its own parent and put ADS-TEC's PLC under its Inc.; a strict
      match on columns lost Atlas's real parents. Match a heading on legal-form
      spelling only (Ltd = Limited, Corp = Corporation …), keep the loose unique
      match for columns, and treat a namesake with another legal form (Covestor,
      Inc. / Covestor Limited) as another company.
- [ ] **A list is not a start date.** A document that lists holdings *as of* a date (an
      Exhibit 21, a 13F, a register snapshot) gives an as-of `source_date`, never a
      `since`: storing the filing date as the start made News Corp's FY2026 Exhibit 21
      "acquire" 200 subsidiaries in 2026. Where older lists exist, their unbroken run
      gives a lower bound — store it with `since_basis` saying so.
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
- [ ] **A source link needs its identifier.** A URL template filled with an empty
      number is a page that does not exist (`…/company/`), and it looks like a bug in
      the panel, not in the data. Build the link only when the number is known, fall
      back to the number inside the node id (`gb-coh:05299520`), and otherwise store
      no URL at all (`industry.ch_company_url`). Test the empty case.
- [ ] **Instant sources stamp the target** with `set_scrape_target`, or the freshness gate
      cannot tell a scraped company from an untouched one and will re-scrape forever.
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
- [ ] **A heavy scrape is an explicit, role-gated action.** One 13F run is ~100 fetches
      (one per holder — the data lives filer-side); that is a contributor endpoint a
      person invokes, never a side effect of opening a panel.
- [ ] **Honour the `country` argument** — `run(query, depth, country)`. Ask the source to
      filter if its API can (Wikidata's `haswbstatement:P17`, OpenCorporates'
      `jurisdiction_code`); otherwise check the single match with
      `country_match.matches_requested` **before the first write**. A match that states no
      country is rejected when a country was asked for. See the plugin guide for why
      EDGAR's own filter is the wrong field.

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

## 5. Being a good client

- [ ] **Rate limit and identify yourself** — `REQUEST_DELAY` after every request, a real
      `User-Agent` with a contact address. Registers block anonymous scrapers, and rightly.
- [ ] **Reuse one pooled HTTP client.** A per-request client re-resolves DNS every time,
      and on this host that made SEC scraping look broken: every fresh connection spent
      ~6s failing over a dead IPv6 route to sec.gov. `curl` looked fine and will mislead
      you — see the host IPv6 note in the ops docs.
- [ ] **Cache what is immutable, never what is live.** A filing keyed by accession never
      changes and can be kept forever (`sec_cache`); a submissions feed, a search result or
      a daily index grows, and caching it is how a scraper silently stops seeing new records.
      Decide per URL family, in one function, and test both sides of the line.
- [ ] **A cap applies to a FIXED order, and only where it saves something.** SPARQL rows come in no
      order; "the first 15 subsidiaries" was a different 15 on each run, and Alcon was Nestlé's
      subsidiary on one rebuild and not the next (findings item 24, 2026-10-31). Sort before
      capping, the records that can be written first, and cap the expensive step (the recursion),
      not the list.
- [ ] **A capped pass that runs again must take turns.** A fixed order makes the cap repeatable,
      and with it the same front of the list is served on every run: the seat-holder pass asked
      EDGAR about fifteen people per company by id, a person asked with nothing found stayed in
      front, and at eleven companies whoever sorted behind the fifteenth was never asked (findings
      item 154, 2026-11-24). Record when each item was last served and serve the ones waiting
      longest first; sort in code when the database has no agreed place for a missing value.
- [ ] **Bound a "newest N documents" read by time, not by count, when N decides who is listed.**
      Fifty newest Form 4s was a request budget that silently became the definition of a
      board: a few officers' repeat filings used them up and Bank of America listed 8 of
      its 29 insiders (findings item 9, 2026-10-31). Read the window the facts live in (every
      director files yearly → 15 months) and keep a count only as a high ceiling. **A ceiling
      a real filer reaches is the old rule again**: the 300-document guard cut TSMC's window
      after eight months, and its seven directors — one Form 3 each, all on 2026-03-18 — fell
      out the day 30 new Form 4s came in (findings item 105, 2026-11-11). Measure the largest
      window over the scrape list and keep the ceiling well above it, warn when it binds, and
      read the window across the index's paging too (EDGAR's inline ~1,000 filings end
      inside JPMorgan's 15 months).
- [ ] **A reader built on "everybody files at least once a year" lists the people the rule
      fits.** The insider window assumed the annual grant; Berkshire's directors get none, and
      the graph held 2 of 13 (findings item 115, 2026-11-14). When a list is derived from
      activity, find the document that states the roster itself (here the proxy's table) and
      join the two: activity alone misses the quiet, a history alone keeps the departed
      (EDGAR's owner list still names Bill Gates), and a summary alone carries last year's
      officers (the same table names a chief executive who retired). Decide which of them
      each kind of person can be trusted from — and take only that kind. Then check the
      join against the people it adds, one by one: the first version seated 33 directors, and
      13 had last filed a grant a year before their colleagues' newest — they had left at
      the meeting the proxy was written for. "Named in the summary, silent in the filings"
      means quiet only where the whole board is quiet, or the person always was.
- [ ] **Looking a person up in their own filings is bounded by how busy they are elsewhere.**
      "The person's newest 20 Form 4s" never reached Kenneth Chenault's Berkshire Form 3
      behind his Airbnb filings, and cost 660 requests for one board. Ask the index that is
      keyed the way the question is — the issuer's owner list, one request — and open only
      the form that is filed once per company (Form 3).
- [ ] **A narrower main path is a test of its fallback — test the fallback with the names it will get.**
      The person-centric Form 4 lookup searched EDGAR with "Robyn Denholm", and EDGAR matches its
      own surname-first spelling from the start, so it had never found a Wikidata-named person;
      the 50-document cap covered for it, and the 15-month window exposed it (findings item 29,
      2026-11-01). Search a register in the register's own name order, and check a fallback's
      hit rate on real inputs when the path in front of it shrinks.
- [ ] **Back off on 429/5xx**, and respect `Retry-After` when it is sent. (A source using `sec_client._get`/`_get_text` inherits this — one capped retry — since the 13F work.)
- [ ] **Retry a stall too, not only a status code, and keep the read timeout short.** A source
      can leave a request hanging with no answer at all; a retry on 429/503 never sees that
      case. sec.gov did this to ~1 request in 30, and each one waited out a 30 s read timeout
      before its data was dropped. The 2026-11-01 rebuild's run-all took about 2× as long on
      the same requests, and Gitlab lost 19 owners (findings items 38 and 41). Measure the
      source's slowest normal answer, set the read timeout a good margin above it (SEC: 10 s
      against 0.63 s), and retry once on a read timeout or a dropped connection.
      Wikidata's helper (`_wd_get`) retried 429/5xx and nothing else until 2026-11-05: the
      2026-11-04 rebuild lost four label searches to one 10 s read timeout each, and with the
      item gone the SEC part behind each resolved the name on its own — T. Rowe Price's
      scrape landed on another legal entity (findings item 54). A lost request is retried
      like a 503 (`_RETRY_ERRORS`); when you add a client helper, grep the existing ones
      for the status set AND the exception tuple.
      **Every request goes through the one helper:** three SEC calls used the client directly
      and got no retry at all, and the DEF 14A reader (`proxy_statement.py`) had its own
      `httpx.get` with no status check, so a 503 page was parsed as the filing (findings
      item 42). Grep for the client's raw `.get(` and for `httpx.get(` when you add one.
- [ ] **Ask for what you already know by key, not through relevance.** A full-text search
      ranks a big filer's one row among thousands at the tail, past any sane sweep; a
      priority list that only reorders what the search returned cannot reach it. Berkshire's
      46 biggest 13F holders were lost this way on 2026-11-01 (findings item 40). When the
      source can filter by id (EFTS: `ciks=`), ask for the known ids explicitly, in batches
      that fit the URL, and log what was selected in the run log, so a loss shows in the
      run, not only in the next rebuild's diff.
- [ ] **A failed request is not an empty answer.** When a section of the scrape rests on one
      request, its failure must not come back as `[]`: that is the answer of "nothing there",
      and the run reads `ok`. SEC's 13D/G browse did exactly that, and the 2026-11-01 rebuild
      lost Gitlab's owners to one timeout with nothing in the run log (findings item 41). Tell
      a 404 (an answer) from a timeout or a 5xx (a loss), and on a loss return `status:
      "partial"` with `failed_sections` and call `mark_scrape_incomplete` (see the plugin
      guide), so the run log says so and the company is retried after the cooldown.
- [ ] **A source that raised is a lost source, not a finished one.** The dispatchers catch
      a source's exception so the others still run — and then stamped the company fresh for
      30 days on what the others wrote. Wikidata's label search for "T. Rowe Price
      Associates, Inc." timed out in the 2026-11-04 rebuild; the SEC part reads the item's
      CIK pointer from the node Wikidata writes, had none, resolved the name on its own to
      the adviser (CIK 80255) instead of the Group (CIK 1113169), and the rebuild's one
      Wikidata retry never re-ran the SEC part (findings item 54). A source that raised
      calls `mark_source_lost` in the dispatcher, the company is incomplete, and the retry
      — on demand after the cooldown, in the rebuild kit's A2 — runs EVERY source again.
- [ ] **Tell the loss where it happens, not where it is caught.** A per-filing failure is
      fine to swallow — one missing Form 4 must not sink a scrape — but then the request
      helper is the only place that sees it. SEC's helper logged "retrying once" and
      nothing after, ~20 callers dropped the error at debug, and the 2026-11-02 rebuild
      could not say which of its 85 retries lost a filing (findings item 45). Log every
      request that ends in an error other than "not there" in the helper, after the retry,
      and count them into the run result (`lost_requests`), so two rebuilds compare.
- [ ] **Never write the current year into a cut-off.** "Recent" is counted from today's
      date: the DEF 14A reader's window was `2026 - 4`, which stops moving on 1 January
      2027 (findings item 48). Take `today` as a parameter so the test can set the clock.
- [ ] **Read a table by its headers, never by position, and never fill a blank.** The DEF
      14A reader took "the last non-empty cell" as voting power and read `*` ("less than
      1 %") as 0.4: a director with no shares got the group row's 92.2 %, and four
      officers a made-up 0.4 % (findings item 47). Expand colspan and rowspan into columns,
      name each column from the header rows, read every value from under its header, and
      keep "less than 1 %" as a flag, not a number. A percent of one class is not a share
      of the votes when the company has another class.
- [ ] **Every entry point honours the switches and writes a run row.** The two proxy-statement
      endpoints called the reader and writer directly: no `SCRAPER_ENABLED` /
      `SCRAPER_SEC_EDGAR_ENABLED` check and no `ScrapeRun` row, so a failed read showed
      nowhere (findings item 42). Route an endpoint through a runner function that checks
      the flags (PermissionError → 403) and opens `record_run` with the company's `entity_id`.
- [ ] **Every figure a writer puts on an edge has a claim, and no writer renames a node.**
      The proxy writer SET `voting_power_pct` with no claim behind it, so nothing said
      where the figure came from and a rebuild lost it, and it renamed people to the
      proxy's spelling (findings item 46). Record the claim (source, filing type, reading
      grade, URL, date) with a key of its own, and leave a node's name to its source.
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
- [ ] **Look at every "nothing found" result, not just the failures.** A status that
      means "the source has nothing" hides parser misses: Exhibit 21 said
      `no_exhibit` for 11 of the 135 SEC filers in the dev graph (filename patterns,
      a list without a table, a list inside the 20-F's notes) and none of them was
      an error. Open each empty result once and check the source really is empty;
      give a different reason its own status (`no_annual_filing`).
- [ ] **A periodic document has a first one, and something before it.** A reader of
      the annual list said `no_annual_filing` for a company that had gone public five
      months earlier: SpaceX's subsidiary list was in its S-1 (Exhibit 21.1), the same
      rulebook item a 10-K carries, and its first 10-K was months away (findings item
      77). When a source's regular document does not exist yet, ask what the source
      filed instead — the registration statement, the incorporation filing — read it
      only until the first regular one exists, and date it by its own filing.
- [ ] **Ask a document what it is before guessing from its name.** Every EDGAR
      document opens with the type its filer declared (`<TYPE>EX-2.1`); a 20-F's
      Exhibit 2.1, the description of securities, is named
      `exhibit21descriptionofsecu.htm` and matched the Exhibit 21 filename pattern
      for 28 of 86 filers. When a source states what a file is, read that first and
      keep the filename as the fallback. **And find the file by what it is, too**: the
      reader still FOUND its candidates by filename, and 281 of 3,638 10-Ks with an
      Exhibit 21 (7.7 %) named it `ex_864720.htm` or `…x10kxexh21.htm` — read as "no
      exhibit" (findings item 81). The filing index page declares every document's
      type; discovery reads that, and the names decide only when it cannot be read.
      Count the misses by the source's own label (documents declared EX-21 that no
      pattern finds), not by the files the patterns happen to find.
- [ ] **A suffix or abbreviation rule needs a word boundary, and a test with the
      values that merely END in it.** The US-suffix pattern (`US`/`USA` at the end of
      a jurisdiction) had none, so "Mauritius", "Cyprus" and "Belarus" mapped to the
      United States for months, and the country is written fill-only, so a fixed
      re-scrape does not correct the stored value. Run a mapping over every distinct
      value the source produces (`jurisdiction_country` over all places of a sweep)
      and look at what lands where.
- [ ] **Prefer what a filing states over a register's metadata about it.** EDGAR's
      `stateOfIncorporation` is the filer's own database entry, checked against nothing:
      New York for HubSpot, Hong Kong for Alibaba, whose 10-K and 20-F covers say Delaware
      and the Cayman Islands (2026-10-30). Read the document's own tagged statement
      (`dei:EntityIncorporationStateCountryCode`) first, the metadata only when it is silent.
- [ ] **A rule "as of a day" must work for today.** The Exhibit 21 "of the fiscal year
      containing D" exists for no D that is today, so the subsidiary evidence of
      `legal_identity` never fired for a maintained GLEIF record (findings item 19). Test a
      dated lookup with D = today as well as with a past D.
- [ ] **A legal form goes only at the end of a name.** Every name key stripped a form word
      wherever it stood: "NV ENERGY, INC." (Nevada) keyed "energy" and the SEC search
      scraped ENERGY FUELS INC for it; "Innovex Co-Invest" lost its "co" (2026-10-30). A
      new key strips trailing forms only (`mapper.strip_trailing_forms`), and its tests
      include a name that STARTS with a form word ("NV Energy", "SA Recycling", "AB Volvo",
      "PT …"). Measure a key change over every stored name before shipping it: how many
      keys change, which groups split, which join.
- [ ] **A legal form of several words goes as a whole.** The name key stripped "Co"
      from "JPMorgan Chase & Co" and kept the "&": "jpmorgan chase &" never matched
      "JPMorgan Chase", nor "& Co" "and Company" (23 dev nodes, 2026-10-29). Test a
      suffix rule with the phrases it is part of ("& Co", "and Company", "GmbH & Co. KG")
      and with a name the word sits inside ("Procter & Gamble"), and keep every key that
      compares names (`normalize_entity_name`, `graph_writer._name_key`,
      `sec_lookup._ticker_normalize`, `sec_13dg_text._significant_tokens`) in step — the
      apostrophe was handled three ways in them ("Domino's" kept it, split off an "s",
      or dropped it) until 2026-10-30; each now calls `mapper.fold_apostrophes` first. The
      accents were the same story: `name_key` and `legal_name_key` folded them, the stored
      `normalize_entity_name` did not, so "MercadoPago Perú S.R.L." minted a twin of GLEIF's
      MERCADOPAGO PERU S.R.L. — 7 pairs on dev. Fold them in the stored key too
      (`mapper.fold_marks`), and fold ONLY the Latin marks: a kana's voicing mark is a
      combining mark as well, and dropping every mark renamed ソフトバンクグループ; NFC puts a
      split kana or Hangul syllable back together. Never ASCII-encode a key every script
      passes through (findings item 65, 2026-11-06).
- [ ] **Join dotted letters before splitting; drop an ambiguous form word only at the
      end.** `_name_key` split "Blackstone L.P." into (blackstone, l, p), so it never met
      EDGAR's "BLACKSTONE LP". A run of single letters, each followed by a dot, is one
      word ("L.P." → "lp", "S.A." → "sa", "J.P." → "jp"; `mapper.join_dotted_letters`,
      #492, 2026-10-30). KG and KGaA are legal forms only as the last word: "Siemens
      Beteiligungen GmbH & Co. KG" keys "siemens beteiligungen", while "KG Mobility Corp"
      keeps its "kg". Test a lone letter ("Toys R Us") and a form word that starts a name
      or sits inside one.
- [ ] **Group the unread results by layout before writing a rule — and write
      none for a layout one to five filers use.** The 61 real subsidiary lists that
      read nothing fell into a handful of layouts; a rule per layout read 51 of
      them, measured on the very filings the rules were written against. On filers
      they had never seen (2025 20-Fs, random 10-Ks) the general rules held (722 of
      739 entries right), while the few-filer readers (names without a place, a
      table without a place column, a scanned page's text layer) got 13 % of 926
      entries fully right and mostly hid a gap in the main reader — removed.
- [ ] **A reader that picks names out of single lines sees no context — check what
      the context does to its output.** The one-per-line Exhibit 21 reader ("X
      Limited, a Hong Kong company") was right line by line, yet a combined 10-K's
      lines are the parent group's list (Duke Energy Ohio's exhibit names its own
      parent and siblings) and "(a subsidiary of Idaho Power Company)" was dropped,
      so the rows came out flat under the filer. Read whole documents of the
      layout, not lines, before keeping such a reader; this one was removed although
      it read 7 % of the lists of a random 10-K sample.
- [ ] **Before fixing a "regression", check its premise across the whole sample.**
      One Lavoro row read as "a second company of the same name was lost"; across
      1,062 filings the same pattern was as often one company with a branch abroad,
      and the fix writes branches as companies. Look at every instance the fix
      would touch, not the one that prompted it — then decide knowingly (the user
      chose the split: what the filer listed, one node per country).
- [ ] **Count what a structural rule does across the whole sample, not on the
      filer that prompted it.** "A heading names the parent" was right for the
      filers it was written for; across 1,889 filers 1,166 of 1,196 heading
      parents were the filer under another name, and a later rule (an unknown
      parent drops the stake) turned them into 190 lost stakes. Tally every
      value the rule produces against an independent check (here: is the named
      company in the list?) before building on it.
- [ ] **A rule keyed on another rule's output inherits its errors — and a
      measured loss stays out of the shared database.** "An unresolved parent
      drops the stake" was right on its own; fed the heading rule's 1,166 false
      parents it became 190 lost stakes. Before keying a rule on a value another
      reader produced, tally that value's error rate; and when the measurement of a
      merged change shows it losing data, hold the write (the Exhibit 21 rescrape
      waited for three fix PRs) instead of letting the fix race the damage.
- [ ] **Measure on filings the rules were not written against, and read every
      name.** A count that went up says nothing about precision: check each entry
      of each gained or changed list against the document. Comparing versions on
      the same HTTP responses (a disk cache) keeps the runs honest and cheap.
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
- [ ] **Ask whose document it is.** One filing can belong to several
      registrants (a utility group's combined 10-K, a REIT and its operating
      partnership): the document is reachable from each of their ids, and it
      describes one of them. EDGAR's SGML header names them all; a document that
      lists the filer among its own rows is not the filer's own, and the filer
      keeps only the branch the document draws under its row (NSTAR Electric:
      40 → 1, Entergy Texas: 66 → 0). Know what the rule costs before shipping
      it: a REIT's operating partnership is one flat row of the 388-row list it
      really holds (Vornado), so it reads nothing — 544 entries over three
      partnerships, accepted knowingly. The sentence above Vornado's table
      ("subsidiaries of both the Trust and the L.P.") is the signal a later rule
      could read.
- [ ] **A filing can carry one document per registrant — each says whose it is.**
      Exelon's 10-K has eight subsidiary lists, Kilroy's two ("Subsidiaries of
      Kilroy Realty Corporation" / "… Kilroy Realty, L.P."): taking the first that
      parsed gave every co-registrant the parent's (findings item 78; 43 of 6,360
      10-Ks of 2026). Read each document's own heading before taking one, match the
      name whole with its legal form, and let a document that names the subject
      count as its own even when it also lists the subject as a row.
- [ ] **A document can list its own subject.** A subsidiary list may open
      with the filer itself (NYT's root line) or carry it among the rows
      (Occidental). Tell it apart by every name the subject goes by, not only
      the one on the node — a leading "The" or EDGAR's "/DE/" broke a single
      name lookup — but keep the legal form ("PBF Energy Limited" is PBF's
      subsidiary) and the place (Perfect Corp.'s Japanese namesake is too).
- [ ] **Trust measured behaviour over documented behaviour.** EDGAR's full-text search
      documents 10 results per page and returns ~100, relevance-ordered where date order
      is needed; GLEIF's thumbnail sizes 400 anything off-bucket. Probe the real API once
      and pin what it actually does in a test, with the doc's claim in a comment.
- [ ] **Prefer complete snapshots over delta replay** when a source offers both. Every
      GLEIF publish is a full snapshot back to 2018 — point-in-time state is a download,
      not a fragile chain of thousands of increments.
- [ ] **A rule that needs facts from two imports runs after each of them.** The GLEIF
      registration-day rule compares an edge (relationship import) with a company's
      LEI registration date (company import). The full import loads companies first,
      the test import loads a family's companies after its relationships, so a pass
      only at the end of the relationship import labelled 0 edges on the test DB.
      Run the pass at the end of both imports (it is idempotent), and test the
      rule against the order the test import actually uses.
- [ ] **Bulk imports take the import lock** (`ImportState key='import-lock'`) so two
      dataset loads cannot interleave, and batch their writes — the dev database sits
      behind a 60-second proxy timeout.
- [ ] **In ArcadeDB SQL an edge's endpoint is `@out` / `@in`, not `out` / `in`.**
      `SELECT out.id …` answers null for every edge without an error, so a lookup
      by endpoint silently matches nothing; `@out.id` works. Verify a new edge
      query against a real ArcadeDB, where a mock would have returned what you
      expected.
- [ ] **Every Cypher anchor by id names its label** — `(n:Entity {id: $id})`, never
      `(n {id: $id})`. Without the label ArcadeDB cannot use the per-type id index and
      scans every vertex type: invisible on the dev graph, >400 s on the full import
      (28M vertices), where one such anchor in the profile's voting-groups query turned
      every company page into a timeout. When you do not know whether an id is a
      company or a person, ask `app.db.anchors.node_label()` (two indexed reads) or
      carry `labels(n)[0]` back from the read that found the node. A source-scanning
      test (`tests/test_cypher_anchors.py`) fails the suite on any unlabelled anchor.
- [ ] **Walk a big type through `app.db.paging.iter_id_pages`, never by `@rid > last`
      or `SKIP`.** Both of those are a full scan per page — fine on the dev subset,
      hours on 14M rows. The pager reads bounded ranges of the `id` index (a lower
      AND an upper bound on every page: ArcadeDB 26.7.3 crashes on a one-sided
      ascending range over a big index) and stops only on an empty page (LIMIT counts
      stale index entries, so a short page is not the last one). Measured: 28M
      vertices in 12 min. Pin any new query's plan with `explain_sql()` in an
      integration test — `FETCH FROM INDEX`, never `FETCH FROM TYPE`.

## 6. Failing safely

- [ ] **A `<>` on a nullable property needs an `IS NULL OR` beside it.** ArcadeDB 26.10.1
      made comparisons three-valued, as SQL has them: `type <> 'voting_group'` no longer
      matches a row with no type (26.7.3 matched it), and five readers silently dropped the
      1,298 typeless entities of the dev graph. That fence is gone — a voting group is its
      own vertex type since 2026-10-26, which is the better fix: a thing that is not an
      entity should not be one — but the rule stays for any negative test on a property
      that may be absent: write it as `(p IS NULL OR p <> …)`.

- [ ] **Not found returns `None`/an empty result, never an exception.** Auth problems
      raise `PermissionError` with a message that says which flag or key is wrong.
- [ ] **An error answer is not an empty result.** Read the body's error field before the
      result key: MediaWiki's action API answers a failure with HTTP 200 and
      `{"error": {"code", "info"}}`, and `.get("search", [])` read it as "no hits". The
      2026-10-28 rebuild lost Alibaba Group's, Naspers' and VeriSign's Wikidata items, and
      the people only Wikidata knew, while the run log said ok
      (`wikidata._api_json` raises since 2026-10-29). Not found is `[]`; could not ask
      raises.
- [ ] **One source failing must not sink the others.** The dispatchers already catch per
      source — which is exactly why a signature or import error can pass as success. If
      your source ran and wrote nothing, make sure the run log says why.
- [ ] **Re-running is safe.** Same input, same graph: upserts rather than inserts, no
      duplicated edges, no double-counted stakes. Check the CLOSED edges after a re-run,
      not only the active ones: a bulk `CREATE EDGE` importer recreates every ceased
      holding beside its old copy, and the post-import dedupe folded only active twins
      until 2026-10-18 (8 of 29 PSC edges on dev doubled, same appointment link and end
      date). It now groups closed edges by end date as well.
- [ ] **A re-run says what the source says NOW.** After the dedupe, read the survivors'
      `source_date`, `source_url` and stake against the new input — not just the edge
      count. The dedupe keeps the OLD edge whenever it carries something the new one
      lacks (a larger stake, GLEIF's `direct` marker), and until 2026-10-18 the fold then
      ranked the source's two statements equal and kept the incumbent's: three PSC pairs
      on dev still cited the 2016 snapshot after a 2026 re-import, and a changed stake
      would have stayed old the same way. `owns_merge.supersedes` now lets one source's
      newer statement replace its older one; the tie rule between sources is unchanged.
- [ ] **Nothing is written before the record is judged.** Country checks, name checks and
      similarity thresholds all belong *before* the first upsert, so a rejection leaves no
      half-built entity behind.

## 7. Switches and rollout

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
- [ ] **Run it once on dev and read what it wrote to `StakeHistory`.** The flap above
      passed every unit test, mutant and integration test; the first real run on dev
      showed it as three history rows for one holder in one run. After a new source's
      first run, list its rows (`SELECT FROM StakeHistory WHERE source_id = …`): more
      than one row per pair from one run, or a `previous_percent` that equals an older
      row's figure, is the writer stating a holding twice. Fix the writer; the rows are
      then deleted and the source re-run (the delete is a dev write — the user's word).
- [ ] **When a vocabulary shrinks, the old rows block the rule.** ArcadeDB refuses to
      declare a REGEXP while a stored row breaks it, and the bootstrap declares rules at
      every start: when `voting_group` left `Entity.type`, the rule sat in `init-schema`'s
      `failed` list until the 38 rows moved. Name the blocked rule in the PR body, since
      the merge deploys itself.
- [ ] **No committed heal before production** (2026-10-27). Production starts from a
      fresh import with the current code, so a repair of what older code wrote is needed
      on dev only, once: a throwaway script, run on the user's word — or dev stays as it
      is (its data may be dropped). After the production start a heal ships with its
      change, runs once, and the next PR removes it. 33 one-off `manage.py` heals were
      removed on 2026-10-27.
- [ ] **Before a module is split, count what its tests replace on it.** `runner.py`
      (4,000 lines, split 2026-11-25) was referenced 685 times from other files, and
      430 of those were not its functions but names it merely imports: `runner.db`
      (104), `runner.get_source_enabled` (74), `runner.settings` (47), the write
      layer. Code moved to a new module with imports of its own would have kept
      passing its tests' *assertions* while running against whatever database the
      environment names. So the moved pipelines reach those names through the runner
      (`runner.db`), one patch still covers them all, and the test edits were
      limited to the functions that moved. `sec_edgar.py`, split the same day, had
      no such names — there a caller reaches a function through its home module.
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
- [ ] **"Not found" and "not asked" are two answers — a lookup must not fold them into
      one.** A helper that returns `None` both when the source knows no such record
      and when the request was lost makes the caller write "unknown" for something
      nobody looked up. The ownership-table step counted a holder whose name search
      timed out with the names EDGAR has no registrant for: two real holders gone
      from a rebuild, no line anywhere (findings item 155, 2026-11-24). Wrap the
      lookup in `sec_client.collect_lost_requests()` — nested, it reports the losses
      of that one lookup and still hands them to the scrape's count — and give the
      loss its own counter, a second try at the end of the pass, and a line for what
      is still lost.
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
- [ ] **A document read on two paths yields the same fields on both.** A 13D/G is read
      from the issuer's list (who owns it) and from the filer's list (what it owns):
      the same document, two readers, two sets of writers. The issuer side stored the
      class a percentage is of; the filer side did not, for years — the question
      "does this filing state its class?" was answered "no" from an edge that only
      shows which reader wrote it (findings item 157: a quarter of the 13D/G edges
      class-less, Mobileye at 101.4 %). When a field is added to one reader, grep the
      other for it; when a field is missing on an edge, open the filing before
      concluding the source does not state it. (Again, findings item 176: the share
      count behind the percentage, on 159 of 663 large holdings — compare the two
      readers' whole output for one filing, not the one field that was noticed.)
- [ ] **A number derived from two documents is stored beside the source's, with its own
      conditions — and the guard is the whole database, read by hand where it surprises.**
      The share of the whole company (findings item 176) divides a holder's count by the
      issuer's cover counts. The first rule passed its tests and the three companies it was
      built for; the dry run over dev then showed what no fixture had: Berkshire's Class A
      is 1,500 Class B (adding share counts is only right for equal classes), a 2021
      statement about a shell company slipped through the split test by coincidence
      (stale holdings are left out now), and three companies whose cover "looked wrong"
      against old statements had a share count that had moved five-fold or more since. List every value above the filed one and every holding
      left without a value, and explain each before the PR.
- [ ] **A pass that selects its work by "what is still open" must run before the pass
      that closes it.** The ownership-table pass reads only companies with an open
      holding; the class-end pass ran first, closed Personalis's last holding the day its
      25-NSE came, and the table pass never wrote the eight holders a rebuild had written
      the day before — they vanished instead of closing (findings item 194). Write the
      order as a rule (`app/finishing.py` RULES), not as a list that happens to be right.
- [ ] **Cross-check a filer-typed number against its neighbours on the same form.**
      A filer can type one field's value into another: MUFG put its 24.12 % into the
      sole power rows, and the reader stored 24 shares of Morgan Stanley beside an
      aggregate of 380 million on the same cover (findings item 192). When a form
      states the same fact twice (rows and aggregate, count and percent), a value
      that equals ANOTHER field and contradicts its twin is the typo, not the fact.
- [ ] **A constant handed to a writer is a value the writer keeps.** The holder side's
      two writers passed `ownership_type="minority"` as a placeholder, but the edge
      writer overrides only `unknown`, so every rewrite from the holder's side turned
      the issuer side's 'majority' or 'full' back into 'minority' — 71 holdings of
      20 % or more, Nestlé's 100 % of Dreyer's among them (findings item 191). Pass
      `unknown`, or what the row itself says; never a guess that looks like a fact.
- [ ] **A "not found" from the source can be a state, not a failure.** EDGAR keeps no
      filing list for a co-reporting vehicle's CIK; the industry fill warned "SIC
      lookup failed … 404" for the same ten CIKs every rebuild (findings item 210).
      Tell a 404 from a failed request, remember it with the day it was seen, and let
      the mark expire — the vehicle can start filing.
- [ ] **A form's printed captions are typed by people.** The Form 15 class was cut
      after "executive offices)"; PartnerRe's cover says "officers)", and its class
      read as the whole address caption (findings item 206). Match a caption in the
      spellings filers use, and check the fallback's output on a real document.
- [ ] **A derived field follows the figure the edge states, not the one it was read
      beside.** A voting group's edge states the bloc's voting power and no stake, but
      its `ownership_type` came from the filer's own percentage: 106 of 180 group edges
      disagreed with their own figure, the Schwartz family's 97.2 % of Bio-Rad typed
      'minority' (findings item 204). When an edge drops or replaces a number, derive
      everything that depends on it again from what the edge keeps.
- [ ] **A holder's name in someone else's document carries words about its scope.**
      A proxy table writes "BlackRock, Inc. and affiliates"; the holder's own 13D/G
      says "BlackRock, Inc." and already counts its subsidiaries. A strict name match
      missed it and Workday's voting power for BlackRock and Vanguard was lost
      (findings item 203). Strip the scope tail before comparing, never the words of
      the name itself ("Capital Research and Management Company").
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
- [ ] **"The newest filing" is the newest one that answers the question.** The
      insider reader took each person's newest Form 3/4/5 as their position; a Form 4
      that only grants units (Table II, no share) answers "what was granted", not
      "what is held", and seven Valvoline officers lost their holdings the day after
      their grants (findings item 160). When a reader keeps one document per key,
      check that the document it keeps can answer every field it is kept for — and
      tell "no rows" from "a row of zero".
- [ ] **A name the cleaner left dirty fails silently at every exact match after
      it.** The table reader cut a holder's address at the first "number, then a
      letter"; "717 5 th Avenue" gave "Slate Path Capital LP 717", "P.O. Box 897"
      gave "… P.O. Box". Both matchers downstream are strict on purpose (the whole
      name against a statement filer, an EDGAR registrant of exactly that name), so
      an 11.7 % holder was written nowhere and nothing was logged (findings item
      164). When a strict match follows a cleaner, list what the cleaner let through
      on real data — every name that still ends in a digit or an address word —
      before trusting the match's silence.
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
- [ ] **A search by a party's id answers for every ROLE the party has — find the field that
      states the role, and test an inferred one against the document.** EDGAR's index
      asked for `ciks=<issuer>` returns the statements about the issuer and the issuer's
      own statements about others. Taking every other party as "a filer about the issuer"
      made State Street's portfolio its holders' list and spent the 300-hit cap on it
      (findings item 166). The first fix read the role from the order of the parties —
      "the subject comes first" held for 108 sampled hits and failed for two of Verisign's
      first hundred; the filing's own page says who is the subject, and the hit's file
      number is the subject's in every case checked. Try a new search on a party that plays
      both roles (a bank, an asset manager), and let a cap count the hits that are used.
- [ ] **A filter you send is a guess until its counts add up.** The index of an
      issuer's 13D/G filers was asked for eight form names, each schedule and its
      "/A"; EDGAR's full-text index answers a form WITH its amendments, and given
      both it returns the amendments alone — Wolfspeed: "SCHEDULE 13G" 50 hits,
      "SCHEDULE 13G/A" 28, the two together 28. No original 13G ever came back, and
      105 of 154 holders were written from a proxy table that had a statement of
      their own (findings item 164). The unit test asserted the list we sent, not
      what the source does with it. For every filter of a source's search, ask each
      value alone and all together once and check that the totals add up — and
      compare the result with a second list of the same thing (the issuer's own
      submissions named 37 statements the index did not).
- [ ] **A cache in front of a rate-limited source is not rate-limited itself.** The
      geocoder asks Nominatim once a second, and read its own cache at the same
      one-at-a-time pace: 4,010 addresses, all answered from the shared bucket at
      ~180 ms a read, took 16 minutes of every rebuild for six real requests. Read
      what you already hold several at a time and keep the source's pace for what
      is left (`geo_cache.warm`). Before parallelising, measure which hop is slow
      (the bucket 180 ms, the database 15), run only READS side by side, and read
      ahead exactly what the sequential code would ask — no more.
- [ ] **A handler that classifies a failure must survive the failure it did not
      expect.** `objectstore.get` absorbs every error and tells a missing key from an
      outage by reading `exc.response["Error"]["Code"]` — `getattr(exc, "response",
      {})` assumed an exception either has a dict there or none at all. botocore's
      read timeout has the attribute, set to `None`; the classifier raised, the
      best-effort cache crashed the import's geocoding, and the rebuild of 2026-11-26
      stopped in step 3. Test the handler with the real exception classes of the
      library (a timeout, a connection error, an error without its body), not only
      with a `RuntimeError` and the one answer you expect.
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
- [ ] **What a history keeps must not depend on which of two writers came first.** One
      13D/G statement is written from two sides — the filer's (the filed percent) and
      the issuer's (the count re-divided by the newest total). The stake history
      writes nothing for a claim's first statement and a pair on its first change, so
      "filed → recalculated" was kept when the filer's side ran first and lost when
      the issuer's did; which came first was the target order and the network
      (JPMorgan → HubSpot: a pair in the rebuild where HubSpot's 13D/G section was
      lost and re-read, none in the next — findings item 213). When two paths write
      one fact in two forms, the later form carries the earlier one with it
      (`filed_stake_percent`), and a test writes both orders and compares the rows.
      And a number we derived is marked as such (`restated`): the timeline told 9
      "reached / dropped below 5 %" events no holder had filed.
      Group what is shown by the key the calculation used, not by the source's
      wording: the recalculation compared classes by `_class_key`, the timeline
      row by each cover's text, and one total stood two or three times (690
      entries for 541 totals — findings item 216).
- [ ] **A name match is as generous as its mistake is cheap — per use, not per function.**
      One shared word between a statement's holder and a table row was chosen to keep a
      statement OPEN (a wrong match keeps a true holding); the same function then decided
      that a table row is COVERED, where a wrong match loses a holder: 26 rows on dev,
      among them 82.6 % of Camping World's Class B (findings item 214). Before reusing a
      matcher, ask what a false match costs at the new place, and simulate the candidate
      rules over the whole graph — the whole-name rule looked safest and would have
      written 212 holders twice.
- [ ] **A person's name is written three ways by three documents; measure before loosening.**
      A proxy table says "Jeff T. Green", "Chris Comparato", "Omid Farokhzad, M.D."; the
      statements "Jeffrey T. Green", "Christopher P. Comparato", "Omid Farokhzad". The
      whole-name match left 11 such rows unpinned on dev and the table's voting power
      never reached the holding (findings item 215). The wider rule was written against
      every measured row, with the pairs it must NOT join as tests first: two founders'
      relatives of one surname, a father and his son ("Jr.", "II"), a company that bears
      a person's alias.
      And look for the matcher that exists before writing one: the first fix added a
      second person-name rule beside `sec_roster.match_owner`, which already did the job
      and found three rows more (findings item 220) — grep the helpers for "nickname",
      "surname", "same_" first.
- [ ] **A lookup table of the world (nicknames, legal forms, country names) exists once.**
      The duplicate-person scan and the scrapers each kept a nickname table: 51 short names
      against 30, 27 only in the first ("Greg", "Rob", "Ed"), 6 only in the second, and
      "Steve" and "Ted" pointing at different formal names. So a proxy's "Greg Abel" met no
      reporting owner "ABEL GREGORY E" while the scan paired the two (findings item 224).
      One table (`names.NICKNAMES`), one comparison (`same_given_name`); a short name of
      several formal names lists each, and a caller that must name one person keeps its
      own exactly-one rule. Before adding a table, grep for the first three entries you
      would write.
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
- [ ] **`register()` validates against the catalogue** — the `KNOWN_SOURCES` entry must
      exist, the kind must match, and the settings flag must be real (Pydantic rejects
      unknown fields, so a test cannot monkeypatch a flag that was never declared). Patch
      `get_source_enabled` at its canonical home (`app.scraper.scraper_registry`), not at
      an importer's alias — a test patching the wrong module reaches the real database.

- [ ] **"None." is a fact; a layout that was unreadable yesterday may be readable once its
      guards exist.** Two of dev's seven zero-row Exhibit 21s said "None." — the filer's
      statement, reported as a missing exhibit for a month; and names-only lists were
      removed in October because combined filings fooled them, then read again in November
      once the filing index's declared type and the own-row rule stood (findings item 82,
      2026-11-09). When a reader reports "nothing found", ask whether the document says so
      itself (a status of its own), and when a layout is dropped, write down which guard
      would let it back in. And a loosened reader is judged on the whole population, not
      its test cases: the first names-only reader passed its six documents and then read
      HCA's state headings, Kroger's d/b/a trade names, a date caption and a street
      address as subsidiaries across the 4,384 cached exhibits — five passes of the
      population guard shaped the guards that the fixtures never asked for.
- [ ] **A filing one reader learned to open belongs to every reader that walks the same
      filings.** The IPO's registration statement was taught to the latest-list reader for a
      company with no annual report yet (item 77) — and the history reader, which dates
      every subsidiary by the oldest list in its run, kept walking annual reports only, so
      the lower bound stopped a year short of the S-1 for 24 of dev's 59 Exhibit 21 filers
      (findings item 79, 2026-11-09). When a reader gains a filing type, list the other
      readers of that document (latest list, registration statement, earlier filing,
      history) and give each the same reach, or say why not.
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
- [ ] **A register's status vocabulary says what a link means — read it before drawing the
      link.** GLEIF puts a `SuccessorLEI` on a RETIRED record (the entity ended, another
      followed) and on a DUPLICATE or ANNULLED one (this registration is not the entity's
      record, that one is): 6,518 + 93 of 35,346 such records on 2026-11-08. Read alike, the
      duplicates became predecessor nodes of their own live record, the register_id merge
      folded them, and self-loop claims stayed behind (findings item 88). The same statuses
      `legal_identity` already treats as "not the entity" for joins; one vocabulary, every
      reader. And a merge that makes a claim's two ends one node drops the claim.

## 8. Tests

- [ ] **Unit tests mock the network** — fixtures captured from real payloads, not invented
      ones. Cover: not-found, auth failure, the happy path, and the person/entity split.
- [ ] **Anything that writes gets an integration test against a real ArcadeDB.** The
      mocked suite has passed while the Cypher was broken more than once; dialect and
      result-shape bugs only surface against the real engine.
- [ ] **Never assert equality on `search_text`.** It has a FULL_TEXT index, so
      `WHERE search_text = 'Apple Operations…'` behaves as a *token* match and counted
      three "Apple" rows where one exact row was meant. Count on `name` or an id.
- [ ] **The no-network guard turns a fail-open check into a silent pass.** A check that
      asks a source and lets the write stand when the source cannot answer (the SEC
      name-match guard, 2026-10-29) is never exercised by a test that forgot to mock the
      call: the guard raises, the check catches it, and the old behaviour passes. Mock
      the call explicitly in every test of the check, assert it was (or was not) made,
      and write one test for the fail-open answer on purpose.
- [ ] **Compare ids in their normal form on both sides.** The guard compared the
      write's padded CIK with a node's bare one and read the same filer as another
      (caught by `test_sec_former_names_it`, not by the new tests). Normalise the stored
      value too (`normalize_cik`, upper-case LEIs) wherever an id decides.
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
- [ ] **A capped list must not be cut before it is filtered.** The 13D/G holder list
      read one 100-entry browse page and dropped the company's own filings after the
      cut: a bank's page was 98 outbound to 2 inbound, and every filing the company made
      pushed an old holder off the end — so the result depended on the scrape date
      (findings item 49). Page until the FILTERED list is long enough (or the feed ends),
      cap the pages, and keep a separate budget for the requests the items cost.
- [ ] **A module cache is test state — fix its start in `tests/conftest.py`.** A
      writer that reads a cached lookup through `db.get_session` (the source data-mode
      cache behind `edge_writes_suppressed`, 60 s) reads it through the test's mock when
      the cache is cold, and a test counting `session.run` calls then passes only after
      an earlier test warmed it (findings item 43: three writer tests failed alone). Give
      every new module cache an autouse fixture beside `legal_identity_caches` /
      `source_mode_cache`, and run a call-counting test alone once
      (`pytest <nodeid> -p no:xdist`) before trusting its count.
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
- [ ] **A job the docs call "periodic" exists as a command and runs somewhere.**
      `deduplication.md` left the twins the scoped post-scrape dedup cannot see to "the
      periodic full scan" — whose only callers were the panel's button and federation,
      so no chain ever ran it, and the 2026-11-04 rebuild kept two pairs the scan rates
      high at once (findings item 55). When a design hands a case to a later pass, name
      the command that pass is and the chain that runs it (`manage.py dedupe-persons`,
      the rebuild's step 7), or the hand-off is a gap with a comforting name.
- [ ] **Fixtures that enumerate edge properties assert against the schema.** The
      edge-parity tests enforce `set(sample) == set(OWNS_PROPS)`, so adding a property
      updates the fixtures — that friction is the feature.
- [ ] **Placeholder values use reserved domains** — `example.com`, `.test`. A made-up
      "real-looking" address has bounced actual email.
- [ ] **A fixture must pass the reader's own gates, like a real document.** The
      combined-filing tests were written with four rows and the indent-tree
      acceptance gate rejected them. The fix is a fixture with enough realistic
      rows (a padding branch), never a loosened gate or a test-only flag. And when
      several fixes leave one base at once, give each its tests in a new file and
      its doc bullets in different places, so the PRs merge in any order (two
      edits to one "Open" bullet conflicted).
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

- [ ] **Preview with real identifiers.** A seeded preview with a made-up company number
      sent the register link to a 404 and the first review round was spent proving the
      link format right (Wienerberger Ltd is 05299520, not 01010101). Seed the real
      number of anything the panel links to, and restart the preview backend after a
      backend change — the frontend's fallbacks hid a field the old process did not
      serve, and the reviewer saw "still showing the name".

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

- [ ] **A percent belongs to the holder written beside it — check the FIRST one too.**
      Chubb's Exhibit 21 cells list shares as "share (holder)"; a bare first
      share is the listed parent's. The reader took the first share as the
      parent's even when it named another holder, and kept it when the parent
      was named with a share of its own further on: Chubb Seguros Colombia 129 %,
      Chile 199 % (findings item 100). Test a multi-holder cell with the first
      share named, and with the parent among the named.

- [ ] **A look-through holding is not a second holding.** A source that states
      both "X is the direct parent of Y" and "Z is the ultimate parent of Y" gives
      two owners of the same shares. `mark-shortcuts` hides the second only where
      it can prove the chain; where the chain is missing (Heineken N.V. → Distribuidora
      La Florida, the link through 3-101-949828 S.A. itself only `indirect`) both
      were drawn and summed — 200 % (findings item 101). Mark an indirect edge as
      such (`direct_or_indirect`), and the ownership summary adds it only when no
      direct owner states a stake.
      A beneficial-ownership statement is a look-through by law: a 13D or 13G counts the
      shares of every company its filer controls, so beside the controlled company's own
      stake it counts them again — BRC's 13D/A on AmBev (71.9 %) beside AB InBev's 61.73 %,
      133.6 % (findings item 102). Look through only CONTROL (a parent/subsidiary link or
      > 50 % of shares or votes) and only a beneficial statement: on dev 226 owner-owns-owner
      pairs were passive (Vanguard in State Street), and 19 Chubb subsidiaries are held
      directly by a parent AND its subsidiary, two parts of one 100 %.

- [ ] **A write that cannot be read back keeps what it replaced.** A merge folds, fills and
      deletes; its log held two ids. When a path destroys information by design, store the
      state before AND after it, so an undo can tell what the path did from what came
      later (`app/merge_undo.py`, findings item 123). And do not identify a record by its
      `@rid` across a delete: ArcadeDB gives a freed record id to the next insert — a
      person written again by an undo had its old id, its edges new ones.
- [ ] **A correction asks where the wrong value came from before it removes it.** On a record
      made by joining two, "this is wrong" has two causes: the value, or the join. Removing
      the value when the join was wrong takes it from the record it is right for — and an
      undo later cannot tell a deliberate removal from a mistaken one. So the removal paths
      (the person edit, the suppress action) stop on a merged person, show the merge and
      whose value it was, and go on only with "the merge is right", recorded; the undo then
      holds back what was removed since (findings item 126). Ask at the moment the answer is
      known — the operator has the complaint in front of them — not when the data is read.
- [ ] **The path a better one replaces is removed in the same change.** The first person
      dedup stayed reachable as an admin route for five months after the scan replaced it,
      marked "legacy" in the docs: no log, no forwarding row, no guard, and after item 123
      no undo picture — one call would have made a merge the rules refuse (findings item
      125). Its tests pinned real rules through the old helper; port them to the path that
      stays, do not delete them with it.
- [ ] **A cleanup is scoped to what the action touched, and deletes by id.** The admin
      route that deleted a company matched it by name (every company of that name went) and
      then removed "the orphans": every person and company in the whole graph without an
      edge. On dev that was 75 records nobody asked about — the Wikidata claims-only
      endpoints, kept without edges on purpose, with 60 claims — and with a full GLEIF import
      most companies have no edge at all. Nobody called it; it was removed (findings item
      127). "Has no edge" is not "is rubbish": a node can be held by its claims alone.
- [ ] **A new row type that names a node by id is added to the delete's list.** `DETACH
      DELETE` takes a node and its edges; claims, stake history, industry codes, the merge
      log (both names in plain text), flags, pins, forwarding rows and the stored image name
      it by id and stayed — a deleted person was still described row by row (findings item
      129). `app.node_forget.ROWS` is the list, next to `merged_ids.REFERENCE_COLUMNS` (what a
      merge re-points); a type with a `*_id` column pointing at a Person or an Entity goes
      into the one it belongs to, with an indexed column, and the integration test's own
      column list (written out, not read from the module — a test that takes its columns
      from the code it checks let three mutants live).
- [ ] **A new public read goes through the suppression guard and into the walk.** The
      filter was written out per route, so ten routes had none: a suppressed person was
      served by `GET /persons/{id}`, drawn in a company's timeline, linked in the provenance
      list and exported in the spreadsheet's Claims sheet (findings item 130). Every read
      asks `suppressions.guard(session)` — `node(id)` for what it is about, `edge(...)` for
      every holding or seat it lists — and
      `tests/integration/test_suppression_reads_it.py` walks every GET route the app
      declares; a route it does not know fails it. A reader that takes rows straight from
      `Claim` or `StakeHistory` (they outlive a deleted edge) filters them the same way.
- [ ] **An identifier can name a predecessor.** A security, a ticker or a CIK outlives the
      company it was issued to: Sirius XM's old CUSIP maps (GLEIF's LEI-ISIN file) to the old
      Sirius, now SIRIUS XM INC. — the subsidiary the filer's own Exhibit 21 lists. The bridge
      joined parent and subsidiary, and the merge turned the filer's edge into a self-loop
      (findings item 94). Before a join on any shared id, check that neither node owns the
      other; a company does not own itself.
- [ ] **A request parameter the source merely tolerated can be refused tomorrow.** The
      two EDGAR name searches sent `count=5`, the number of candidates they use;
      browse-edgar took any number until November 2026 and then began answering HTTP 400
      to everything outside its own page sizes (10 … 100, 500). One rebuild lost 540
      requests, a company's whole SEC part and seven persons' SEC identity, and every one
      was logged as a request "lost to the network" (findings item 132). Send what the
      source's own interface sends (its page-size list), keep the number you use in the
      code that cuts the answer, and pin the sent value with a test against the source's
      list. After a rebuild, group the lost requests by HTTP status before reading them as
      network loss: hundreds of 400s on one endpoint are the source changing, not the line.
- [ ] **A probe for every endpoint the source's scraper depends on**
      (`app/source_contracts.py`): one request for a record that does not go away, sent
      through the scraper's own function and held to the one thing the scraper reads.
      EDGAR changed what its search page accepts and nobody heard of it for a week
      (findings item 132); the daily `probes` check and the `refused` count in
      `manage.py alerts` are what would have said so the next morning. A source whose
      host is new goes into `SOURCE_HOSTS`, or neither check sees it. And note in
      `docs/operations.md` where the source announces its changes, if it does. A check that
      reaches a source must be off in every test by default (`_no_source_probes` in
      `tests/conftest.py`): the integration suite calls a plain `alerts.collect()`, and
      the first CI run of the probes sent twelve real requests and failed on them.
      "Every endpoint" needs a list to be held against: the probes covered six of EDGAR's
      pages and not the insider page, which then served a maintenance page to three requests
      of four for a day while the rest answered (findings item 153) — a rebuild met it as
      rosters "lost to the network". A test now holds the probes against the request types the
      calls are counted by. And an endpoint that fails some of the time gets through a probe
      that asks once and is retried: ask it several times, each of which must answer.
- [ ] **Count the source's calls by what they ask for, and measure before you cut them.**
      A source with more than one endpoint gets a rule in `source_calls.request_type`
      (EDGAR: `SEC_TYPES`), and a new endpoint of a typed source a rule of its own — a
      test holds every EDGAR URL the scrapers name to one. A rebuild's 17,800 EDGAR calls
      were one number: the name list (findings item 135) was built to save the name
      searches, and a sample by hand then showed them at 4 % of a scrape and the filer
      record at 70 %.
- [ ] **List every form that carries the fact, not the two you met first.** The insider
      window read Forms 3 and 4; Form 5, the annual statement in the same XML, is the only
      filing some directors ever make about an issuer, and they had no seat (WesBanco,
      findings item 119). When a source has a family of forms for one fact (3/4/5, 13D/13G,
      10-K/20-F/40-F), read the form list from the source's own documentation and name the
      set once, in one constant — the form tuple stood in three places here.
- [ ] **A document filed by several parties is listed under one of them — ask who the
      others are before concluding that somebody did not file.** The insider window keys a
      Form 4 by its first reporting owner; a director who reports jointly with the fund
      they sit for is a later owner, so the roster rule "a director the window lacks, on a
      board that files yearly, has left" refused Innovex's Jason Turowsky a seat he holds
      (findings item 118). And do not swing the other way: the relationship flags of a
      joint filing are copied to every filer, so "every later owner flagged director" would
      have seated 31 fund entities. Keep the independent evidence (the proxy names the
      person) as the condition and use the joint filing only to answer the one question it
      can — did this person file.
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
- [ ] **A list the subset cannot compute is shipped, with its source and date.** "The same
      registered office" is evidence that two namesakes are one person — unless the office
      is a formation agent's, and half of all UK companies sit at one. Counting companies
      per address in the graph finds those on a full import and none on dev's 281 UK
      companies, so the rule would have been safe in production and wrong in every test
      (findings item 124, step 3). The 23,847 postcodes are a data file computed from the
      full company register; the graph count stays as the net for other countries. When a
      rule needs a population statistic, ask whether the development data can supply it.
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
- [ ] **Test what a signal means when it DISAGREES before using it as a veto.** Two register
      entries with different identity-verification days looked like two people. Among
      names only one person bears the days differ in 4 % of the groups — one person,
      verified again by an agent. As a veto it would have held back one true merge in
      twenty-five; as evidence when it AGREES it is wrong in 0.002 % (item 124, step 5).
- [ ] **When the importer starts keeping a field, the change detector must start seeing it.**
      The PSC refresh compares a digest of "everything the graph stores" per record, a
      hand-written list of fields — and its tests said, rightly at the time, that the
      identity-verification details must NOT move it. Step 5 of item 124 began storing the
      verification day; the digest still ignored it, so a record that gained a day would
      never have reached the refresh (found in step 6). Grep the new field's source key in
      every reader of the same record — the mapper, the digest, the dry-run counters — and
      add it so that records WITHOUT the field keep the digest they had (here: appended only
      when present), or the whole register looks changed.
- [ ] **A log row is keyed by the id of the day.** The merge log stores the keeper's id when
      the merge ran; the keeper is later merged into somebody else, or learns a filer number
      and is re-keyed (`wd:…` → `sec:…`). "The merges of this person" asked by its present
      id found none of the earlier ones (findings item 124, step 7). Collect every id the
      node has had from the forwarding rows first, then ask the log — and test it with a
      chain and a re-key, not with one merge.
- [ ] **A source that outgrows one file is split by what each part reads, and the
      move is proved to be only a move.** `sec_edgar.py` reached 5,100 lines and was
      split into eleven modules (2026-11-25, see
      [`sec_edgar_scraper.md`](sec_edgar_scraper.md), *Where the code lives*). Three
      things kept it safe: a script moved the code and rewrote every reference, so no
      line was retyped; a syntax-tree comparison showed all 280 top-level items
      unchanged apart from the module prefix; and a caller reaches another module's
      function through the module (`sec_client._get(...)`), because a test patches a
      function where it lives — an imported copy (`from sec_client import _get`)
      would keep calling the real one and the test would reach the network.

## 9. Documentation

- [ ] `KNOWN_SOURCES` entry: **id** (the Source node's stable id — part of the data, the same on every instance), type, label, url, description, kind, credibility, quality.
- [ ] [`data-model.md`](data-model.md) if the source adds a property or a node type.
- [ ] [`api-reference.md`](api-reference.md) if it adds or changes an endpoint.
- [ ] A deep-dive under `docs/` if the source needed real research to understand — see
      [`sec_edgar_scraper.md`](sec_edgar_scraper.md) for the shape.
- [ ] The source list in [`sources.md`](sources.md) (and the README's documentation table when a topic is new), so the catalogue and the code agree.
