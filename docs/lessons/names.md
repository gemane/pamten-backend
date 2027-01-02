# Lessons: Names

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Keep the source's spelling](#keep-the-sources-spelling)
- [Persons](#persons)
- [Legal forms and decorations](#legal-forms-and-decorations)
- [Aliases, former names and names in time](#aliases-former-names-and-names-in-time)
- [Matching by name](#matching-by-name)

## Keep the source's spelling

- [ ] **Do not re-case a name the source already writes properly.** A blanket
      `.title()` meant for EDGAR's old ALL-CAPS names also hit the three in four that
      arrive in ordinary casing ("LLC" → "Llc", "BlackRock" → "Blackrock"), and because
      another path wrote the same node as spelt, one filer had two names and the diff of
      two rebuilds showed its group as gone and new (findings item 182). Normalise only
      what needs it, in one function every path of the source uses.

- [ ] **Keep values as the source gave them.** Do not strip a legitimate `C/O …` line or
      "normalise" a name to make a downstream tool happy — fix the tool-facing side. A
      stored value that no source ever said is a lie the graph cannot walk back.

- [ ] **A name is replaced by credibility, never by arrival order.** Write `name_credibility`
      with the name, and let an existing node take the incoming name only when the source
      is at least as credible AND the name is the source's own for that id (EDGAR's name for
      the CIK, the register's for its number) — not the spelling another filing uses for
      someone else. The SEC writer kept whatever name it found, so 23 filers showed the
      Wikidata label of whichever source ran first (2026-10-27 rebuild). Keep the replaced
      name as an alias.

## Persons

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
      Read what the record's own casing says before normalising it away: "MEJIA BARBERENA
      Sebastian" marks a two-word surname in capitals, and the rule "a record with a
      lower-case letter is properly written" both kept the capitals and cut the surname
      after one word — "BARBERENA Sebastian MEJIA" (item 232).
      A second place that repeats the first is evidence only when somebody wrote it
      anew: "/s/ HUANG CHARLES" under the record HUANG CHARLES is the record pasted into
      the signature box, and the rule "the signature agrees, so the record is in spoken
      order" stored two directors surname first (item 233).
      A second spelling that fails the exact match may still answer the question asked
      of it. A signature with an initial for a middle name or one letter wrong is no
      spelling to copy, but it does give the ORDER of the record's words — and the record
      cannot say where a surname of several words ends ("Maia Maria Fernanda Nazareth
      Teixeira de Souza", item 234). Take from each place only what it can vouch for.
      And measure each idea before building it: for the co-filers (item 187) the
      signature gave 0 of 28 names and the name list alone was wrong once in four,
      while the record comparison was right 24 times in 25.
      An exact comparison also needs a fallback for the near miss: a record that spells
      one word otherwise ("SCHERBAKOV" for a block typed "Shcherbakov") proved nothing
      and the block stayed surname first, though the second-best rule knew (item 229).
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

- [ ] **Structured "person" fields still carry companies.** Form D's relatedPersonInfo
      has firstName/lastName — and fund filings put their GP LLC in them, with a literal
      `N/A` first name. Field structure is not a person guarantee: strip the filler,
      then apply the entity-suffix veto before minting anyone.

- [ ] **Classify people with `is_person_name`** and know it is a heuristic. Registers list
      corporate nominees as officers, and `is_nominee` marks holders of record who are not
      beneficial owners.

- [ ] **A merge chooses a name too: by its grounds, never by which entry happens to stay.**
      América Móvil's Patrick Slim Domit had two entries, one named by the family's Schedule
      13D and one by EDGAR's record turned on a guess, equally connected, both names of 18
      letters. The entry the database listed first stayed, with its name: "Patrick Slim Domit"
      after one rebuild, "Domit Patrick Slim" after the next, and in a scrape of that company
      alone it was Carlos who stood surname first (findings item 399, 2026-12-27). Grade
      every name where it is read, let the merge ask the writers' rule, and end every choice
      with something of the entries' own (the name, the id).

- [ ] **A tie settled by the alphabet is settled against the accents.** The rule above ended with
      the name in alphabetical order, "no judgement". But 'o' comes before 'ø' and a capital
      before a small letter, so at every tie the plainer spelling won: of five entries Companies
      House has for one director, four with the ø, the fifth gave the name (findings item 446,
      2026-12-29). It was one person of 2,925; in a register where nearly every entry has one
      company the tie is the ordinary case. Ask first which entry knows more, then let the order
      decide, and look at what the order prefers on real names, not on "a" and "b".

## Legal forms and decorations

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

- [ ] **A pattern for the end of a name begins once.** `\s*/…$` can begin at every space of a
      row, and from each it reads on to the end before it gives up: a row twice as long takes
      four times as long, and in the search a visitor writes the text. Begin at the first of
      the row (`(?<!\s)`), give back nothing that was read (`\s*+`), and test with 50,000
      spaces. A changed pattern has to leave every key as it was: old and new were compared
      over 2.6 million names (EDGAR's list, GLEIF's file, the UK register, and names with
      signs and spaces put in at random), and none differed.

- [ ] **A suffix or abbreviation rule needs a word boundary, and a test with the
      values that merely END in it.** The US-suffix pattern (`US`/`USA` at the end of
      a jurisdiction) had none, so "Mauritius", "Cyprus" and "Belarus" mapped to the
      United States for months, and the country is written fill-only, so a fixed
      re-scrape does not correct the stored value. Run a mapping over every distinct
      value the source produces (`jurisdiction_country` over all places of a sweep)
      and look at what lands where.

- [ ] **Survey a source's decorations before writing the rule that strips them.** EDGAR's
      tag after a name takes eight shapes on 52 dev names ("/DE/", "CO/MN", "/NY", "/E9/",
      "/London/", "/ CAN", "Co/The", "\\"), and three keys had grown three rules, each
      catching some (2026-10-30). Query the real names first, make the result the test
      table, and give every key the one helper (`mapper.strip_edgar_tag`). Query the
      source's names, not only ours: a ninth shape stood in EDGAR's own list all along
      ("CHURCHILL CAPITAL CORP X/CAYMAN", 105 names), and Infleqtion, Inc. kept the name
      it had given up, because that one was no former name of its record (2027-01-02).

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

- [ ] **A field that holds a name holds whatever the filer typed into it.** The structured
      Schedule 13D has an element for the reporting person's name, and the reader took it as
      one: a director of SpaceX stood on the site as 'Roelof Botha ("Rb")', beside "Dr. James
      I. Healy ("Healy")" and a company with its former name behind it (findings item 354).
      The reader of the old text covers cut all of that, because there the name had to be
      found first. When a source moves from text to fields, carry the cleaning over; run the
      cleaner over every name the graph has and read what it changes. And run it over every
      name on disk: the rule for a former name knew the one spelling of its day, behind a
      comma, and left "(f/k/a FIG Corp.)" one filing further on (findings item 382). Read there
      what a name is used FOR as well: with the former name gone, the page of a filer that
      EDGAR's index still knew by it was not found any more.
- [ ] **Clean a name where it is read, not where it is shown — and on both sides of a comparison.**
      Titles and degrees were taken off in the functions that show a name. The rows of a
      schedule were still compared as typed, so "Arie Belldegrun, M.D." was not EDGAR's
      "BELLDEGRUN ARIE" and seven of his statements were dropped; and "Philip A. Norcross,
      individually and in his capacity as Manager and Trustee" was judged a company before
      anybody cleaned it, by the "as" (findings item 380). The first attempt at the older
      covers then cut the page's name alone: a header that types "NOUBAR B. AFEYAN, PH.D" no
      longer found the page it had always found. Reading every saved document with the old
      and the new code showed it, no test did.
- [ ] **A holder's name in someone else's document carries words about its scope.**
      A proxy table writes "BlackRock, Inc. and affiliates"; the holder's own 13D/G
      says "BlackRock, Inc." and already counts its subsidiaries. A strict name match
      missed it and Workday's voting power for BlackRock and Vanguard was lost
      (findings item 203). Strip the scope tail before comparing, never the words of
      the name itself ("Capital Research and Management Company").

## Aliases, former names and names in time

- [ ] **A register's record is about today, a document about its day.** A 13G names its parties
      without a number, and the reader looked for the name in EDGAR's record of the filer.
      Franklin Resources became "FRANKLIN TEMPLETON INC" on 2026-08-14, and from then on 118
      statements it had signed before named nobody and were dropped (findings item 377).
      Compare a document with the names in force on its date. Its older covers had the same
      fault in the filer's own scrape: Triarc's were searched for "Wendy's Co".

- [ ] **A step that finds nothing says so where somebody reads it.** Those statements were
      dropped at INFO in every rebuild since October; a probe written for something else found
      them. Where a reader gives up a document, log a WARNING with the document, what was looked
      for and where, and put the line among the checks of a rebuild.

- [ ] **A register's list of former names is a list of spellings, with the present one in it.**
      EDGAR's `formerNames` closes an entry at every check and every changed comma: Morgan
      Stanley was "formerly" MORGAN STANLEY until yesterday, Apple "APPLE INC" until 2019. The
      timeline left out only a former name equal to the current one letter by letter, so 26 of
      323 "Renamed" rows went from a name to itself (findings item 337). Compare each step with
      the name that FOLLOWS, by letters and digits; keep the stored list as the source gave it.
      The legal form stays part of the name ("SA" to "SAB", "АД" to "ЕАД" is a change), and the
      comparison must know more than ASCII, or every Japanese name equals every other.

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

- [ ] **A knowledge base's alias is not the register's name — a node that bears the name
      beats a node that merely lists it.** Wikidata's one item for T. Rowe Price carries
      "T. Rowe Price Associates, Inc." as an alias and points at the GROUP's CIK, while the
      adviser of that name is a filer of its own (CIK 80255, the 13G/13F filer, a Maryland
      subsidiary on the Group's Exhibit 21). The resolver ranked both exact and let the
      item id decide, so the scrape list's "T. Rowe Price Associates, Inc." meant the
      Group whenever Wikidata had answered and the adviser when it had not (findings item
      54, 2026-11-05). Rank the node's own name and the register's other names above an
      alias (`name_search._rank`); an alias still finds the node when no node bears
      the name. When a knowledge base conflates two legal entities, name BOTH in the
      scrape list, each by the name its register uses.

- [ ] **A record that gains a name changes what that name means — ask again for every name.**
      When companies kept Wikidata's label beside the register's name (findings item 411), 141
      names that had found nobody found their company, and "Foxconn" the Taiwanese parent
      instead of its Czech subsidiary. It also sent "Domino's Pizza LLC" to DOMINOS PIZZA INC,
      since a label without a legal form counted as agreeing with every form, and "The Bank of
      New York Mellon" to the bank's parent, whose label it is. Two rules came of it: a name
      that states no legal form says nothing about one unless it is the record's own
      (`name_search._form_disagrees`), and all else tied, who bears the name goes before who
      is also called it (`_rank`). Before such a change is merged, resolve every name the
      graph holds with the old data and the new, and read each answer that differs.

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

- [ ] **A name in a filing is the name its filer had then.** A writer that joins an id to
      a node by name must check the id's register name **now**: BlackRock's pre-2024 13G
      filings name "BlackRock Inc." under the old parent's CIK, and the GLEIF node of the
      2024 parent took that CIK (2026-10-29). Compare on words, not on a similarity score
      (`graph_writer._name_key`), never overwrite an id the node already carries, and
      apply the same check to every fallback match (a name prefix took Tencent Music's CIK
      onto "Tencent"). And a record WRITTEN from a filing is named by the register, not by the
      filing: the check stood only where a namesake was in the way, and 91 companies nobody
      had scraped bore a name they had given up, 16 a security's title cut at 28 letters
      (findings item 371). Whoever reads the register for the name keeps what else it says of
      names: the former ones, dated.

- [ ] **Two papers that bear one name need not mean one company.** A statement answers a
      later paper's row only while its filer still bears the name on that later day. The
      old BlackRock signed its 13Gs of January 2024 "BlackRock Inc."; the proxies of 2026
      list "BlackRock, Inc.", the parent set above it that autumn. By the name alone the
      old statement covered the row at 94 companies, and the page showed the figure of
      2024 on a subsidiary (findings item 469, `former_names.gave_up`). Ask it wherever a
      name on one paper is matched to a name on another, and in the pass that looks for
      what is missing as well as in the one that writes.

- [ ] **A record that learns its present name learns whose it is now, not whose it was.** Once
      every company was written under the register's name with its former ones (item 371), Barclays
      Global Investors' reports of 2004 and 2007 belonged to "BlackRock Institutional Trust
      Company", and one shared word made them answer for the row "BlackRock, Inc." in the proxies of
      2026: BlackRock's 7.1 % of Apple was not written (findings item 479). Compare a paper with
      the names of its own day (`former_names.taken_after`); a later name counts whole or not at
      all. The other way round stays loose, for a paper may be behind with its names. When a fix
      gives records more names, ask every rule that takes "any of its names" what each one now does.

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

## Matching by name

- [ ] **Choosing among the few names of one document is not matching names across the graph.**
      The strict rule (the same words) is right where a wrong match writes into somebody else's
      node. Among the four rows of a cover, one of which IS the filer, it dropped the statement
      over a middle name or a "+" for an "&" (findings item 377). Take the nearest, with a floor,
      and count the words of both names: by the shared words alone a sister fund with one word
      more is as near. Measure it on every saved document, then on names spelled wrong on
      purpose.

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

- [ ] **A name-only row does not override a register-identified company's legal form.** The
      matching key strips legal forms so that two spellings of one subsidiary meet — and so
      "Flex Co., Ltd." (VIAVI's Chinese subsidiary) met FLEX LTD., the Singapore group with
      its own CIK, and "Advanced Micro Devices GmbH" landed on AMD itself (findings items 87
      and 83, 2026-11-09). A node that carries a hard id is a known company: when the row
      states a form and the node's names all state one, and none agrees, the row is another
      company and gets its own node. Keep the lenient match for rows without a form and for
      nodes without a hard id; measure the change over every filer's list before merging
      (the guard: old rule vs new over all Exhibit 21 rows, read-only).

- [ ] **Match a name as strictly as its writer was careless.** A heading
      ("subsidiaries of WISeKey") and a parent column ("Seaspan Holdco III") come
      from the same filer with different care: a loose match on headings made the
      row "WISeKey SA" its own parent and put ADS-TEC's PLC under its Inc.; a strict
      match on columns lost Atlas's real parents. Match a heading on legal-form
      spelling only (Ltd = Limited, Corp = Corporation …), keep the loose unique
      match for columns, and treat a namesake with another legal form (Covestor,
      Inc. / Covestor Limited) as another company.

- [ ] **A name match is as generous as its mistake is cheap — per use, not per function.**
      One shared word between a statement's holder and a table row was chosen to keep a
      statement OPEN (a wrong match keeps a true holding); the same function then decided
      that a table row is COVERED, where a wrong match loses a holder: 26 rows on dev,
      among them 82.6 % of Camping World's Class B (findings item 214). Before reusing a
      matcher, ask what a false match costs at the new place, and simulate the candidate
      rules over the whole graph — the whole-name rule looked safest and would have
      written 212 holders twice.

- [ ] **A list of words that say nothing needs an answer for the name made of nothing else.**
      "Fund", "Partners", "Capital", "International", "Investors" and single letters were left out
      before two holders' names were compared, and that is right for "Vanguard Group". Of "M Partners
      Fund LP" nothing remained, so no table ever named it, and the proxy that lists it with 5.47 %
      ended its holding (findings item 467). An empty set shares nothing with anything and raises
      nothing: where a filter can leave nothing, say what holds then (here the whole name), and run
      the filter over every name there is to see whom it empties.

- [ ] **A name the cleaner left dirty fails silently at every exact match after
      it.** The table reader cut a holder's address at the first "number, then a
      letter"; "717 5 th Avenue" gave "Slate Path Capital LP 717", "P.O. Box 897"
      gave "… P.O. Box". Both matchers downstream are strict on purpose (the whole
      name against a statement filer, an EDGAR registrant of exactly that name), so
      an 11.7 % holder was written nowhere and nothing was logged (findings item
      164). When a strict match follows a cleaner, list what the cleaner let through
      on real data — every name that still ends in a digit or an address word —
      before trusting the match's silence.

- [ ] **A lookup table of the world (nicknames, legal forms, country names) exists once.**
      The duplicate-person scan and the scrapers each kept a nickname table: 51 short names
      against 30, 27 only in the first ("Greg", "Rob", "Ed"), 6 only in the second, and
      "Steve" and "Ted" pointing at different formal names. So a proxy's "Greg Abel" met no
      reporting owner "ABEL GREGORY E" while the scan paired the two (findings item 224).
      One table (`names.NICKNAMES`), one comparison (`same_given_name`); a short name of
      several formal names lists each, and a caller that must name one person keeps its
      own exactly-one rule. Before adding a table, grep for the first three entries you
      would write.

- [ ] **Key the table with the function that keys the question.** The table of countries held "u.k.", and
      the lookup took the last dot off what it was asked: "u.k" is no entry, so the entry was never found,
      for "U.K." of all places (findings item 410). Build the table through the same function, and look every
      entry up once by its own spelling. Then ask the reader every name of the source's own list (EDGAR's page
      of 308 states and countries: 13 had no country and one a wrong one) before collecting cases one by one.

- [ ] **Of several that bear the name, say which one and why. The first answer is the database's.** A
      query with a limit and no order gave the writer one of two "infy consulting", and which one changed
      from rebuild to rebuild: a count that swung by one for 25 rebuilds, with no commit to blame (findings
      item 410). Order by what tells them apart (the legal form, a register's id), then by something fixed,
      so that nothing is left to the order of writing. Test it by writing the same companies in every order.

- [ ] **`[a-z0-9]+` is no pattern for the words of a name.** It takes an accented letter for a
      space: the person check read "George Muñoz" as "george", "mu", "oz", so he never met the
      SEC's "George Munoz", and a name in Cyrillic or Chinese had no words at all (findings
      item 352). Fold first (`app.searchable.fold`), then split on what is no letter in any
      script (`[^\W_]+`). The company keys had been folded since item 65; the person's, five
      functions further on, had not. So grep for the pattern, not for the function: every
      place that cuts names into words has to give the same words.

- [ ] **What a key cuts off, it declares to be nobody's difference — check that against
      the list it searches.** The tickers lookup cut the legal form, "Group" and
      "Holdings" off both names and compared the rest: 'BRC S.a.R.L.' was BRC Inc., 20
      listed companies were not found by their own title (Graham Holdings Co → GRAHAM
      CORP, UBS Group AG → UBS AG), and three rebuild targets scraped another company for
      weeks ('Investor AB' → INVESTORS TITLE CO as a character prefix; findings item 264).
      Three checks would each have shown it: look every entry of the list up by its own
      name (20 found another), count the keys several entries share (19), and run the
      targets' names with a form through it. And before writing a table of what
      contradicts what, ask the source: the five right matches that stated another form
      were all names EDGAR's filer record lists as former — the register decides which
      names were one company's.

- [ ] **Run the guard against the live source before calling a stricter rule right — and
      make it fast enough to run twice.** "Another legal form is another company" passed
      every test and the replay of the tickers file, and the live search of the 190
      targets then lost 'Roche Holding AG': EDGAR's ROCHE HOLDING LTD is the same Swiss
      company in English, with no former name to say so. The form states a KIND of
      company (share company, private company, partnership) in one of many languages,
      and only another kind is another company (findings item 264). The first replay
      took 60 minutes a side because every lookup parsed the 7,600 titles anew; read
      once, it took under two — a guard that slow is run once, and this one had to be
      run three times.

- [ ] **A value several documents can state needs its grounds stored beside it — "first
      write wins" makes the schedule the author.** A person's name was written when the
      node was created and never looked at again: found by their CIK, the writer
      returned. Rachel de Oliveira Maia signs her own form at Petrobras and an attorney
      signs the one at Vale; Vale is scraped first, so she stood as "Maia Rachel de
      Oliveira" — the record turned on a guess — with her own spelling read a minute
      later and dropped. The reader knew which of its three answers it was giving and
      handed on a bare string. Pass the grounds with the value, keep the better, and
      settle a tie by a fixed order, so that reading the same documents in another
      order gives the same node (findings item 238; 9 of 167 persons with several forms).

- [ ] **A name compared by its share of words must not carry words that are no part of it.**
      A joint cover's page for "Putnam LLC" is headed "Putnam, LLC. d/b/a/ Putnam
      Investments"; with the trade name counted, its one shared word was one of five, and
      The Putnam Advisory Company's page — one of two — was taken for the filer's: 0.6 %
      stored for 4.3 %. Whatever a score divides by (a header, a title, a row) is cut to the
      name first: the trade name behind a "d/b/a", an I.R.S. line, boilerplate (findings
      item 281; the first try added an exact-match pass, which a mutant showed to be
      redundant once the name was cut).

- [ ] **What a comparison leaves out must still settle a tie.** Legal forms and "Holdings" are
      dropped before two names are compared, since filers write them any way they like. Sister
      companies differ in nothing else: "Baidu Holdings Limited" and "Baidu, Inc.", the L.P. and
      the LLC of one fund manager. They came out level, and the first in the document won: 2.3 %
      of Forward Air read for a filer with 16.5 %. Ask of every "best match" what happens when
      two are equally good; "the first" is a guess (findings item 379).

- [ ] **A name match over a list of everybody must be tried on the list of everybody.** The 13F
      reader's rule asked for "a majority" of the words and took half; it was written against
      the lookalikes met so far (Agilent, Palantir and Sidus Space for SpaceX) and tested on
      them. The rows beside a company's own are every listed company there is: over 681,298 of
      them it gave 432 of 1,207 companies the shares of somebody else, and a CUSIP three filers
      gave was stored as the company's own (findings item 360, 2026-12-24). What found it was
      a second company: the fix of another defect was replayed on TSMC as well as on the one
      company dev reads, and The Taiwan Fund came with it.
      - Build the whole table once, offline — here every (CUSIP, name) of 371 tables, with
        the issuer known from the number — and count false and missed for each variant. Four
        of six variants that looked right were not: shortened words made Newsmax of News Corp,
        a lost word made Bank of New York of Bank of America, the node's aliases made
        Liberty Media of QVC Group.
      - Where a register's own code names the thing (a CUSIP's first six characters), the code
        decides and the name only finds the code: the strict name misses 29 % of the rows,
        the code none.
- [ ] **One letter is a slip or another person: say what tells them apart, and where it may
      be asked.** Transocean's group had a former member "FREDERICK W. MOHN", who is Frederik
      W. Mohn of the same three parties (findings item 366). Between strangers one letter
      proves nothing. Inside one filing group it does, unless it is the last letter (Christine
      and Christina, Daniel and Daniela), or a number, an initial or the same page says two.
      Replay such a rule over every name on hand before it ships: 1,201 pairs of names on one
      company, one more join, right.
- [ ] **A founder bears the company's name.** The lookup of a table's holder asked for a
      company of the name or its key first, and "Ralph Lauren" has the key of RALPH LAUREN
      CORP: the row of the man who holds 85.5 % of its votes found the company itself and was
      passed over as its own (findings item 384, 2026-12-25). A name with no legal form is
      never the company it is a row of; with one ("Flex Ltd." in Flex's table) it is. Try
      every name lookup on the names the subject itself bears.
- [ ] **Where an edge says who belongs together, ask the edge.** A 13D group's parties are its
      `MEMBER_OF` edges. The sum of the votes knew them by the names on the group's cover, and
      a party whose entry stood under another name was added beside its own group: 102.56 % of
      América Móvil's votes (findings item 399, 2026-12-27). A name is for finding an entry
      the graph has no link to yet, or one that stands twice.
