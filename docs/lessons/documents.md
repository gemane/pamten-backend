# Lessons: Reading documents, forms and tables

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Whose document, and which one](#whose-document-and-which-one)
- [Tables and layout](#tables-and-layout)
- [Fields, codes and captions](#fields-codes-and-captions)
- [Statements by several parties](#statements-by-several-parties)
- [Unreadable and empty](#unreadable-and-empty)
- [Reading a statement out of prose](#reading-a-statement-out-of-prose)
- [Reading with a model](#reading-with-a-model)

## Whose document, and which one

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

- [ ] **Prefer what a filing states over a register's metadata about it.** EDGAR's
      `stateOfIncorporation` is the filer's own database entry, checked against nothing:
      New York for HubSpot, Hong Kong for Alibaba, whose 10-K and 20-F covers say Delaware
      and the Cayman Islands (2026-10-30). Read the document's own tagged statement
      (`dei:EntityIncorporationStateCountryCode`) first, the metadata only when it is silent.

- [ ] **"The newest filing" is the newest one that answers the question.** The
      insider reader took each person's newest Form 3/4/5 as their position; a Form 4
      that only grants units (Table II, no share) answers "what was granted", not
      "what is held", and seven Valvoline officers lost their holdings the day after
      their grants (findings item 160). When a reader keeps one document per key,
      check that the document it keeps can answer every field it is kept for — and
      tell "no rows" from "a row of zero".

- [ ] **A filing one reader learned to open belongs to every reader that walks the same
      filings.** The IPO's registration statement was taught to the latest-list reader for a
      company with no annual report yet (item 77) — and the history reader, which dates
      every subsidiary by the oldest list in its run, kept walking annual reports only, so
      the lower bound stopped a year short of the S-1 for 24 of dev's 59 Exhibit 21 filers
      (findings item 79, 2026-11-09). When a reader gains a filing type, list the other
      readers of that document (latest list, registration statement, earlier filing,
      history) and give each the same reach, or say why not.
- [ ] **What a person types by hand is typed wrong too — and a sibling reader may know how.**
      The Form 3/4 reader cut a signature line at any slash, so "s/ Name" lost its mark there.
      The structured 13D/G's took off "/s/" alone, and a holder of Oklo would have been
      renamed "s/ Samuel H. Altman", on the best basis a name can have (findings item 348).
      One pattern in one place, fed with the variants both have met. The same goes for a
      footnote's mark: the matcher of a company's owner list took "(1)" and "†" off a name,
      the signature reader did not, and an executive of Toyota was called "Gill Andrews Pratt
      (1)" (findings item 416; `names.without_footnote_marks` serves both now).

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

## Tables and layout

- [ ] **Old code against new shows what a change does, not what both miss.** The replays below
      had run for five weeks when a second, independent reader (a model) read 100 of the same
      tables: 48 of 432 holders were wrong or missing in ours, and 22 of them for one cause no
      replay could show, a footnote's letter or sign left on the name (findings items 387 and
      425). Before a reader counts as good, have a sample read by somebody who does not know
      its answers, and list its answers that match nothing: a name found nowhere is more often
      misread than unknown.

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
      And a cut that hangs on ONE sign misses every value without it: the address was cut at
      its first digit, so "One MetLife Way" and "State Street Financial Center" stayed on the
      holders in 30 tables (findings item 338). A cut by words needs a counter-example per
      word before the replay: the 944 proxies hold no "Trust Company of the West", which the
      first version would have cut to "Trust Company".
      And a holder read as nobody is not only a row missing: the table is also asked who has
      LEFT. "683 Capital Management", cut at its number, was unnamed in Mereo's table, so its
      true 8.18 % was ended (findings item 347). Of each value a reader cannot place, ask what
      its absence is taken to prove.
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

- [ ] **Read a table by its headers, never by position, and never fill a blank.** The DEF
      14A reader took "the last non-empty cell" as voting power and read `*` ("less than
      1 %") as 0.4: a director with no shares got the group row's 92.2 %, and four
      officers a made-up 0.4 % (findings item 47). Expand colspan and rowspan into columns,
      name each column from the header rows, read every value from under its header, and
      keep "less than 1 %" as a flag, not a number. A percent of one class is not a share
      of the votes when the company has another class.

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

- [ ] **A table that summarises other filings is older than they are.** An issuer's
      ownership table speaks as of a record date weeks before it is filed; a holder's own
      statement can end after it (Berkshire's 13G/A on Pool closed 2026-03-31, the proxy of
      2026-03-26 still lists 8 %). Before writing a row from the summary, ask whether the
      primary statement for the pair is open or ended after the summary's date — then the
      statement speaks, and the summary must not reopen it. Name its holders strictly
      (exact name, exact EDGAR registrant, never a person minted from the summary's
      spelling): a fuzzy match put "MUFG" on "Morgan Stanley MUFG Securities" (item 86).

- [ ] **A list that names every holder above a threshold is evidence of who is not one —
      match generously, and through the statement's own group.** A proxy's 5 % table
      ends a 13D/G whose holder it no longer lists, but it names a group by its
      controlling person ("Warren E. Buffett and affiliated entities" for Berkshire's
      13G on Occidental): look for the holder under every reporting person its
      statement names, and its parents. A role is not a group — Malone chairs Qurate,
      and his own row would have kept Qurate's old Liberty 13D on Sirius XM open. A
      wrong match keeps a statement open; a missed one ends a true holding (findings
      item 99).
- [ ] **A list is evidence only for what it is asked to name — read the rule that asks for
      it.** The proxy's table lists the holders of more than 5 % of the VOTING classes
      (Regulation S-K, Item 403). News Corp's and Fox's have a column for the non-voting
      Class A and name nobody for holding it, so the day those two tables became readable
      they would have ended Vanguard's 8.35 and 7.19 % and Dodge & Cox's 5.4 %, all of
      Class A (findings item 384, 2026-12-25). When a reader learns a new layout, list what
      the ABSENCE of a name in it would end, not only what its rows add.
- [ ] **A table the reader does not recognise is silent — count the documents that gave
      nothing.** The ownership-table reader knew a table by a header cell saying "Name" or
      "Beneficial Owner". Franklin Covey heads its names column with the table's day ("As
      of November 30, 2026 | Number of Common Shares | Percentage of Class"), so two
      proxies in a row read as holding no table, nothing said so, and the 8.7 % holder the
      table names fell out of the graph a year later, when its last statement grew older
      than the window read without a row asking (findings item 334, 2026-12-22). A reader
      that returns "no rows" for a document that has the thing is the same failure as a
      wrong row, only quieter: when a reader is replayed over every document held, list
      the documents it reads nothing from and open a few (119 of 944 proxies here).
      And widen a recogniser only under the replay: the first rule that read Franklin
      Covey's table also took two equity-plan overhang tables ("Shares available for
      awards — 8.07 %"), four funds' tables of what a trustee holds of other companies,
      and two tables of preferred holders as if of the common stock.
- [ ] **What a table holds says what it is, where its heading does not — and follow the case
      that started it into the graph.** Those 119 documents were opened six weeks later: 80
      were recent, and 72 of these stated a 5 % holder under nothing, a section line or
      "Name | Total | %". Ralph Lauren's own company was one, his 100 % of Class B and
      85.5 % of the votes in no graph. A line only such a table has ("5% Stockholders:", "…
      as a group"), the address the rule asks for, or two of the large asset managers by
      name tell it, and the names stand where the rows begin: 66 of the 80 read, no row
      lost (findings item 384, 2026-12-25). A document read by HALF is worse than one not
      read, where a missing name ends something: Cardinal Infrastructure's second table held
      its three founders, and their 45, 29 and 29 % were ended as "no longer named". Only a
      run of the real pass on a copy of the database showed it.
      Three things the replay by counts did not show:
      a percent column can be of something else (a share-ownership guideline "achieved":
      61.01 % for a director), so read every changed row; an earlier finding's guard stood in
      the way of two of the rules, and its test said why; and the row alone changed nothing
      — "Ralph Lauren" has the name key of RALPH LAUREN CORP and was passed over as the
      company itself, one function further on.

## Fields, codes and captions

- [ ] **Read every box of a form before you take its word for today.** A Form 4 says
      "Director" of whoever was one on the day of the trade, and a box at the top says that
      the person is no insider any more. Nobody read the box, and forty people stood as
      sitting directors and officers who had left. List the form's fields from its schema,
      not from the filings that looked interesting, and say for each what is done with it.
      Then ask what else makes a filer tick it: at a takeover the whole management does, and
      goes on working (findings item 472).

- [ ] **When a guard is keyed on HOW a value was read, check the other ways of reading
      it.** The 13F path refused a foreign issuer's share count only when it came from
      the 20-F cover (`underlying`); the same count served by the XBRL concept API passed
      whole, and TSMC's ADS holders were understated five times (findings item 179).
      And sample the real rows before choosing the rule: "every 13F row of an ADR issuer
      is the ADR" was the plan until one of TSMC's eight sampled filers turned out to
      hold the Taiwan share itself — so the rule goes by each row's CUSIP and title.

- [ ] **A code can tell what its label hides; then look who else has such a code.** Managers
      count bonds as shares on their lists, one of them under "CMN", and the title says nothing.
      The number does: a bond's has a letter in the seventh place. So have iShares' bond funds,
      and a London number behind two zeros, whose check digit fits one time in ten; only a list
      of every row such a rule would drop showed them. Count the rows as well, not one example
      for each title: that had made 4,859 out of 4,206.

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

- [ ] **A field that marks a row may be left out: ask how such rows say it then.** A 13F table
      marks an option in `putCall`; 15 filers leave that empty and call the security "PUT" or
      "CALL", and 682,000 puts on TSMC stood as shares. Two signs offered themselves, the title
      and the number, whose 90 or 95 in place of the class means an option. Try each sign on
      every table there is before choosing: the number also stands on 91 shareholdings of New
      Jersey's police pension fund, and "call" on funds that sell them. The title that says it
      and nothing else holds for all but perhaps three of 2,235 rows (findings item 361).

- [ ] **A placeholder in a field is not a value.** Form 4's title box says "See Remarks"
      when the title is in the remarks box; five dev seats carried the placeholder as
      their role until 2026-10-25 (`sec_insiders._officer_roles` now reads the remarks — only
      when they read as a title, since a sentence there can describe a post at another
      company — and falls back to "Officer" rather than ever storing the pointer). Look for the
      source's own "see elsewhere" / "not applicable" / "other" tokens before storing
      a free-text field as a fact.
      A single sign can be such a pointer: Chubb's "Executive Vice President and*" goes on
      behind the star in the remarks, "*Chief Financial Officer". Taking the star off, the
      first idea, would have tidied the name and lost the office (findings item 425). Before
      a cleaner drops a character, read in the filing what it stands for.

- [ ] **A field of free text can state several facts: return all of them, and look at the
      words the rule passes over.** A Form 4's title box was read for one office, in a fixed
      order, and the first one found was the seat. "President & CEO" was the president, and 29
      companies on dev had no chief executive although their own filings name one; "President,
      Automotive" was the president of the company, since nothing looked at the other word
      (findings item 468). Read such a field word by word, and let a word nobody knows limit
      what stands beside it. Then list the values of the column: 255 different roles on 1,448
      seats, and companies with a chief financial officer and no chief executive, had been
      there to see.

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

- [ ] **A list field in the graph may be one joined text in the source — count the values
      before mapping them.** Companies House states an officer's two nationalities as one
      text, "British,American" (33 of dev's 1,105 serving officers), and the demonym table
      knows neither half of it joined: the PSC mapping would have stored the text whole,
      beside `GB` and `US`. Split on the source's separator, map each part as the other
      sources do, drop a repeat ("British,English" is `GB` once), and write no field —
      never an empty list — for a person without one.
      **And give the register's other reader the same function.** The import of the persons
      with significant control reads the same field of the same register and went on storing
      "British,Irish" as one word. Dev's subset has nobody like that; the full register has
      62,000, and 125,000 more whose one word ("Afghan", "Hong Konger") the table lacked,
      because it had been filled from what dev shows. A register with a fixed list of words
      is counted once in full: the file is on disk, and it takes two minutes.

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

- [ ] **Booleans come in more than one spelling.** EDGAR's Form 3/4 relationship flags
      are `1` in older filings and `true` in newer ones; reading only `1` silently dropped
      Apple's new CEO. Accept every spelling the source has ever used, and test with a
      real recent document, not one written from the schema.

- [ ] **A form's printed captions are typed by people.** The Form 15 class was cut
      after "executive offices)"; PartnerRe's cover says "officers)", and its class
      read as the whole address caption (findings item 206). Match a caption in the
      spellings filers use, and check the fallback's output on a real document.

- [ ] **A register's status vocabulary says what a link means — read it before drawing the
      link.** GLEIF puts a `SuccessorLEI` on a RETIRED record (the entity ended, another
      followed) and on a DUPLICATE or ANNULLED one (this registration is not the entity's
      record, that one is): 6,518 + 93 of 35,346 such records on 2026-11-08. Read alike, the
      duplicates became predecessor nodes of their own live record, the register_id merge
      folded them, and self-loop claims stayed behind (findings item 88). The same statuses
      `legal_identity` already treats as "not the entity" for joins; one vocabulary, every
      reader. And a merge that makes a claim's two ends one node drops the claim.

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
      Nor is it the fields alone: whoever reads the document hands on ALL it is about. The
      filer's reader took one line of a joint 13D, its own, and the graph knew Cascade at Deere
      and not William H. Gates III, who signs beside it. What one side writes of a document the
      other side gives to the same writer, and asks first whether it is there already (findings
      item 394).

- [ ] **A pattern for a number must say where the number begins.** `\d{1,2}\.?\d*` after a
      lazy "anything up to 300 characters" matches inside a longer figure: Investor AB's
      ".0076%" of Edison Schools was read from its third digit, as a 76 % holding of a
      company it held a hundredth of a percent of (findings item 266; twenty years in
      the source, seen the day the holder was first scraped). Write the number's whole
      grammar — the digits before the point, the form without them — and forbid a digit
      before it. Then replay old against new over
      the stored documents: the guard read the 1,543 text covers behind dev's holdings and found the same
      misreading in four more statements (".89%" as 89, ".01%" as 1.0, ".2%" as 2.0).

- [ ] **A caption is found by its words; the answer beside it has more than one place.**
      The date of event was read only where it stood directly above its caption, as an
      HTML cover prints it. A typed cover draws a rule between the answer and the caption
      ("12/31/2014 - ------- (Date of Event …"), another writes the caption as a label
      with the date after its colon — a third of the text covers behind dev's holdings
      (511 of 1,543) gave no date, silently, and each statement counted by the day it was
      filed: Janus Henderson's 13G on Access National, about 12/31/2018, as a holding
      eleven days after the company's merger (findings item 271). A field that may be
      `None` needs its `None`s counted over the stored documents once — a reader that
      returns nothing for a third of them is not being careful, it is not reading.
      Then count the other fields of the same form. The class title three lines above the date
      had the same fault for two weeks more: one typed cover in six gave none (findings
      item 364). And count again when the code around it has changed: a year after the date's
      place its spelling was still one of three — 541 of the 16,237 covers in the store were left out,
      written "DECEMBER 31,2012", "31-Dec-20", "December 31 st , 2019". Take the whole store for
      that, not what stands behind the graph: the next company brings the next filer. And look at the answers as well as the gaps, sorted by whether they hold a word of
      their kind: 190 covers gave "NRG Energy Inc" as the class of the shares, since a few
      filers print each caption above its answer.

- [ ] **Read a free-text field by what people write in it, not by what it asks for.** Item
      5(e) of a Schedule 13D asks for a date, and a date was all the reader took: 15 of the
      203 answers that give one. "October 28, 2026." failed on its full stop, 175 are a
      sentence, and 78 holdings stood as current beside a statement calling itself the
      last (findings item 390, 2026-12-25). A field that is never read looks like a field
      that is never filled. So list ALL its answers first, folded to their shapes (dates and
      numbers replaced), and read every shape once. Then look for the same words outside
      the field, and in the typed form from before there was one.
      Test each wording by its misfires, not by its hits: "no longer required to file"
      added nothing and was wrong once; "ceased … five percent" stands in contracts and
      in the form's own caption.

- [ ] **HTML in a field is read by a parser, and only its beginning.** The credit of a picture on
      Commons is HTML. A pattern took the tags off and looked for the end of every hidden
      element: it left "JPMorgan Chase &amp; Co." as it was, and its time grew faster than the
      text. How long such a field is, whoever edits the page decides. `media._plain` hands
      the first 20,000 characters to the parser; the longest of 179 real ones has 643.

## Statements by several parties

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

- [ ] **Who files for a group is one of its parties, not the group.** The holding of a joint
      13D took the row of the filer: 16.08 % for the family that holds 66.87 % of First
      Citizens' Class B, and "0 %, gone" for the Gabelli companies, whose filer never holds a
      share itself (findings item 376, 2026-12-25). It was right for AB InBev's pact, where
      every party reports the bloc, and that was the case it was written for. Ask of a
      document with several rows which of them speaks for all; read the total where it states
      one, and prove it (between the largest row and the sum of the rows, with the percentage
      that fits, or equal to that sum to the share: the percentage a person types beside the
      right count may be of last year's total, as at Ferrari); else take the largest row as the least, never the sum. And call a group
      gone only when all of it is.
      The first wording found covered 48 statements and looked complete. What showed the
      second one, Gabelli's, was listing every sentence whose NUMBERS fitted and whose
      words the rule had passed over: three in 700 were left, each read by eye.
      And a new figure takes the old one's whole way, not only its place: the filer's
      percentage is divided again by newer share totals after the reading, the group's was
      not, and QXO would have gone from 27.5 back to the 35.9 % it once filed. No replay of
      the reader could show it. It showed when each group ON THE GRAPH was matched to its
      own document.
      And it belongs only where the several are written as several: a statement whose
      members nobody lists is written as the filer's own holding, and that one was kept, at
      0.0 %, for what the others hold (item 401, two cases).

- [ ] **A newer statement can come from another filer of the same group.** Supersede by
      corporate group, not only by filer id: a parent holding company reports its
      subsidiaries' shares, and after BlackRock's 2024 reorganisation the new parent's
      13G stood beside the old parent's on 32 companies — read as one stake twice
      (findings item 34, 2026-11-01). Tie the two through a stated control link
      (Exhibit 21, GLEIF), never a name, and keep a subsidiary's own later filing.

- [ ] **A node that stands for several parties must be asked for each of them.** A filing
      group is one node with one edge, "Voting group · 12 parties", and bears nobody's name
      or CIK. Every query that asks who holds a company by the owner's name or number passes
      its parties by. The table pass did: Nelson Peltz's row in Wendy's table counted as
      open, his 13D/A of 2011 was fetched for it, and 26 % of fifteen years ago stood beside
      the group's statement of 2026, which names him (findings item 395, 2026-12-25). And ask
      for those of the document's day, not of today: a company that left Mid Penn's group in May
      was a party when the table of March named it, and its 9.6 % stood beside the group's 10.1 %
      (findings item 383). When a new kind of owner node appears, grep for every query that
      reads an owner's name, alias or CIK and ask what it answers for that kind. Both times
      thousands of tests had passed; the real pass, run on a copy of the database, showed it in
      one line.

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
      **And the graph needs the rule as well as the reader**: a reader sees the
      statements of one reading, and what another scrape had written stood beside
      the newer report (Farallon at Agios twice, findings item 385).

- [ ] **Of a statement by several, ask whose figure you show — and what it is of.** A fund
      family files through any of its companies: ICONIQ Strategic Partners III reported 0.7 % of
      Procore for itself and 9.4 % for all 24 who signed, and the graph said 0.7. Worse where the
      one who files holds nothing: Manulife's 0 % beside its adviser's 6.17 % of First Watch read
      as a sale. The rule existed for the other form, a Schedule 13D (findings item 376), and
      nobody had asked it of this one; 252 of 5,005 joint 13Gs stated half a point or more than we
      showed. Take one party's whole line, not the largest of each figure, and say beside it that it
      is the report's. And replay it over the statements that end something too: with the largest
      line in every report, Cruden's exit from News Corp (38.6 %) became a last report of 0.5 %, the
      rest another signer keeps (findings item 385).

- [ ] **"The filer's newest statement" is one per position, not one per filer.** Bio-Rad's
      family files a Schedule 13D for Class A and another for Class B, under one number. The
      reader took the newest of the filer, Class A's, and 97.2 % of the votes of Class B were
      nowhere, without a line in any log (findings item 358). Before "newest wins", ask what
      one filer may report on side by side: classes, funds, accounts. And before a second
      position is written, ask for proof that it is one: a statement about the other class as
      old as this one. Without that it may be the same shares under the name they had before
      a merger. A holder who files alone has the same two schedules, and waited four weeks longer,
      since that proof was written for groups (findings item 375). There is more to ask than
      dates. The security's number is the issuer's and changes with a merger; an amendment says
      which one of its schedule it is, so No. 1 after an original goes on with it, and No. 7 after
      an original belongs to another. And what two documents say of one position may overlap:
      shares that can be turned into the other class stand in both, and a sum has to know.

- [ ] **Read the form's own "last report" box, not a threshold on the number.** A 13G
      below 5 % ticks Item 5 and stops filing: a statement that ends the reporting,
      not the holding. Only a 0 % was read as an end, so 578 dev holdings under 5 %
      stood as current (findings item 35). Keep such a holding, dimmed with its own
      reason; decide by the box (XML field, the cover's mark, the sentence), never by
      the stored percentage — re-divided by a newer share count, it is not the filing's.

## Unreadable and empty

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

- [ ] **"Not read" is not one answer.** A reader that returns nothing for a document it
      was asked about has usually decided something on the way — it is another company's,
      it is the asker's own filing, one field defeated it while the others were read —
      and a caller that must be careful with "not read" is then careful with all of
      them. The class-end check kept an issuer held on any statement it got nothing
      from: SINA's own 13G/A on Weibo, three years after SINA's shares had ceased, and a
      cover whose percentage was unreadable but whose date said plainly that it spoke of
      a day before the end (findings item 247; 19 checks at 12 issuers). Let the reader
      say why it set a document aside, and let each caller decide what that reason means
      to it; keep "nothing closes on what was not read" for what really was not read.
- [ ] **Look at everything a guard throws away, once, over all the documents there are.** A
      rejection is a line in a log nobody reads. The check that a typed 13D/G is about the
      company it was filed under had thrown away 304 of 16,245 covers, and 281 of them
      wrongly: a line of dashes between the name and its label had taken the place of the
      name's beginning ("lding Company, Inc" for CommScope Holding Company, Inc.). Count as
      well how often the guard had nothing to judge by: on 2,683 covers it had read no name
      and let everything pass, a stake in an iShares fund filed under BlackRock's number included.
      (findings item 488)

## Reading a statement out of prose

- [ ] **Two names in one document are no relation: read who the sentence speaks of, and what
      ties them.** The first try at "a filing names the person with the other company" took the
      distance between the two names. It found Nelson Peltz's signature 640 characters from the
      word Unilever in an exhibit about Wendy's — a list of investments — and called it proof.
      What holds is one sentence: the person as its subject (or "he", with nobody named since),
      a post, and the company the post belongs to. "Chairman of Alpha, announced the merger with
      Beta" has a person, a post and a company, and still says nothing about Beta (findings item
      276).
- [ ] **Test a reader of prose with every wrong question as well.** The six pairs it was
      written for all passed at the first working version. Asking the same rule for every
      director of a report against every company the report names (73 people, 103 companies, six
      documents) showed at once whom it had given a colleague's post. Keep the passages that
      went wrong as test cases, in the document's own words.
- [ ] **A word in a sentence is about one person, not about everybody the sentence names.** The
      reader of the 8-Ks looked for "resign", took every name in the sentence and gave them its
      day. An announcement names the one who goes, the successor, and a new director who once
      retired from a bank: 33 of the 58 seats it had ended were still held. Ask the word whom
      it is about, when, and what of; and no answer to one of the three is no fact (findings
      item 471).
- [ ] **Let a form contradict the prose.** Before trusting a sentence look for a structured
      record that could not exist if it were misread. Who has left a company files no insider
      form about a later day, so a seat that cites such a form stays open whatever the sentence
      seemed to say. On dev nine seats are held by that alone.
- [ ] **A pattern for a word must have one way to read it.** Letters, then "a mark or a capital or
      neither, then letters", any number of times: a word of n letters can be cut in 2^n ways,
      and all are tried where the next word does not fit. 24 letters took three seconds, and a
      filing that lost its spaces has words of forty. Let each part begin with something the
      part before it cannot hold, and try the pattern on one long word that must not match.
- [ ] **Build a reader of prose on all the documents there are, not on the two at hand.** The
      first one was written from two filings. The 713 items read since gave each rule its
      sentence, showed after every change what it reads otherwise, and showed which rules never
      changed anything: those came out again. Then try what everybody writes and none of the
      documents happens to say: "from Chief Executive Officer to Executive Chairman" had ended
      the chair as well.
- [ ] **A text that tells of a change states the old value first.** TAL's cover says since 2017
      that one receipt for two shares became three receipts for one. The reader took the first
      number, and UBS's holding read six times too large. Look for "from", "before" and "until"
      around every value a text states, and for the same fact said the other way round ("three
      representing one"): a sentence nobody had a pattern for was the one in force.

## Reading with a model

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
      The budget is ONE, for every reader and every process: one module is the door to the
      model and a test fails when a second one imports the SDK; the text is counted by the
      API, not guessed from its length; the worst case is written to the shared ledger BEFORE
      the request and checked after, one entry per request, so that two commands at once see
      each other and no entry is read, changed and written back; and every failure counts too
      much, never too little (a third reader was planned with a "small limit of its own" —
      the user: the model must stop before the limit, whoever asks).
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

- [ ] **Let a model point at the value and let code read it.** A figure a model writes down
      looks the same whether it is right or not. The second reader of the ownership tables
      (`second_reader.py`) gets a table as numbered cells and answers with cell numbers and
      copied words. Then there is something to check: the name has to stand in its cell, the
      figure in the holder's row, and the heading above it must not say something else. Keep
      the cells as sent with the answer, and take the values from them anew at every reading:
      a better check then needs no new question, and a change to our own reader moves no cell.
- [ ] **A second reader adds and corrects, it takes nothing away.** Where two readings of one
      document meet, decide first what a bad answer can do. Here a row both read alike stays
      ours and unmarked, a row that differs takes the model's cells and says so
      (`read_by_model`), a row ours alone has stays, and the names the model saw can keep a
      holding from being ended but end none. So an empty or careless answer changes nothing.
      Compare the readings row by row before building: of a hundred tables the model was right
      on all 432 holders and our reader on 403, and what differed was twenty rows of companies,
      eleven of them names. And leave the rule what the rule does as well: it dates a table as
      surely as the model does, so nobody is asked about the day.
- [ ] **Spoil the answers on purpose before you trust the checks.** Real answers were all right,
      so they say nothing about what a check catches. Moved to the row below, to the next
      column or to the next name, one holder at a time, 2,336 spoiled answers showed that 42
      get through, and where: mostly in tables that name one holder twice.
- [ ] **Know when to stop writing rules.** Three signs together say that a text is a model's:
      each document words the thing its own way, the last rules each read one document more, and
      code can still check an answer against the text. The announcements who leaves which post
      (8-K Item 5.02) had all three after some fifty rules, with a dozen real departures unread.
      A list of subsidiaries has none of them, and a rule reads it for nothing.
- [ ] **"Not mentioned" is no answer, so ask for the opposite by name.** A reader that may also
      take something away has to say so about the one it concerns. The model lists who leaves
      and, separately, who has a post and stays. Only a name on the second list ends what our own
      reader had found about them; a name on neither, or one whose entry failed a check, leaves
      it. So a careless answer costs nothing, and "Jane Roe, whom the text calls retired from a
      bank, stays" can be said.
- [ ] **An answer in the document's words still has to find our own.** The model said rightly
      that somebody was no longer "Chief Accounting Officer and Controller". The graph calls the
      seat "Chief Accounting Officer", so it stayed open, and with our own cruder reading it had
      ended (findings item 486). Test the way from the answer to the record too, with the names
      the records really have, and count what the answers change there: 37 answers looked up in
      the filings were all right, and two of the twenty-two changes in the graph were wrong.
- [ ] **Compare a quotation without its spaces.** Filings lose them, double them and set them
      inside words ("On Ju ly 31 , 2023"), and a model copies what it reads. Marks, dashes,
      accents and capitals are the filing's typesetting as well. What is left is still the text's
      own order of letters, which nobody hits by accident.
- [ ] **Ask about what a rebuild will read, not about what the graph shows today.** A seat that
      has ended here is open again in a rebuild until its announcement is read, so the companies
      whose seats have all ended are asked about too.
- [ ] **What was paid for must be findable after a crash.** A batch of questions is answered
      within hours, and the run that sent it may be gone by then. Its record goes to the bucket
      as soon as it is sent and leaves it only when the answers are kept; the next run fetches
      it before it asks anything new, and the answers are booked under keys of their own, so
      that fetching twice counts once.

- [ ] **A broad guard decides who is asked, never what is answered.** Where words alone
      hold a figure back (a 13D/G that speaks of warrants stays as filed), let a model read
      only the held-back ones, and let its answer do one of two things: lift the guard, or
      give the numbers for a better figure — each only through a check that could fail.
      Make the check arithmetic wherever the source prints one: the parts must BE the
      cover's count to the share, the stated total must give the filed percent. And do not
      turn that check into the reader: 32 of 92 statements stated a pair that adds up and a
      total that fits, but pairs add up by chance (197,109,065 + 197,109,067) and which of
      two numbers is the held one is not in the numbers. What the answer cannot settle (a
      cap, another class, "unclear") stays exactly as it was.

- [ ] **A check that asks for a quote of every number refuses what the source proves another
      way — and a proof counts only where it could have failed.** The explanation check
      wanted the held and the unissued count each printed in a quoted sentence; filings say
      "Includes 2,467,828 shares issuable upon exercise of warrants" and never print what
      is left, or list two notes and never their sum: 78 of 298 answers were refused, 30
      of them with a stated total that reproduces the filed percent. Loosen such a check
      only onto a second number of the same document, and test that number's power first:
      for 16 of the 30 the total fits with and without the unissued shares (427 shares of
      140 million move no percent), so it proves nothing and they stay as filed; 14 are
      admitted. Replay old against new over every stored answer before the change ships —
      the diff is the guard (14 refused → split, nothing else moved). And look for the
      answer that names no number: it passed with a quote alone. "No unissued share" stood
      for three statements of Millennium's on a clause every one of its statements carries
      (findings item 260), so it needs the stated total's proof as well. Look at what such a
      check refuses after every paid run, too: "a cap's percent proves nothing" had turned away
      the answers whose count is the cap's share of the class and the warrants together, to
      the share. The percent is the cap; the count is not, and it proves (findings item 491).

- [ ] **A percentage each holder computes for itself is shown, not added.** A 13D/G percent
      counts the holder's own warrants, options and notes in its count and in its total
      (Rule 13d-3(d)(1)), so every holder has a denominator of its own: Wolfspeed's
      holders made 108.2 % as filed, with nobody wrong. Keep the filed figure on the row —
      it is the holder's statement — and add up what can be added: the issued shares among
      the count, over one total (`held_shares`, 93.9 %). A cap changes the percent, not
      the shares already issued: Renesas's "39.9 %" is its blocker, its 16,852,372 shares
      are 31.5 % of the class. And say on the page that the sum is of another number than
      the rows, or the list reads as a mistake.

- [ ] **A run over many cases tells "this case failed" from "nothing can be asked".** The
      first run of `statement-explanations` stopped at its 56th of 298 statements: one
      answer (Crestview on Camping World) was cut off at the longest answer allowed, the
      model's door raised the same error as for a missing key, and the loop stops at that
      error. Nothing was kept for the case either, so every later run would have paid for
      the same cut-off answer and stopped at the same place. A failure of one case — paid
      for, and the same when asked again — is kept with the case, counted, and passed; only
      what blocks every case (no key, a token limit, a store that cannot be written) stops
      the run. Size the longest answer from answers seen, not from the fields of the schema:
      the estimate was 2,000 tokens, the longest good answer of the first 62 took 1,691.

- [ ] **A title that contains the thing's name is not the thing.** The class-end rule looked for
      "common", "ordinary shares" or "shares" in the class a Form 15 / 25 names, after cutting
      out the phrases known to be something else. Every title nobody had listed passed:
      "Common Stock Purchase Rights" (a rights plan — Southwest), "Warrants, each exercisable
      for one share of common stock" (Chesapeake), "Mandatory Convertible Preference Shares"
      (Weyerhaeuser), and "American Depositary Shares, each representing one Ordinary Share"
      — the receipt, whose end closed a holder of Teva's ordinary shares (findings items 235,
      246). 14 of 311 class ends at dev's issuers were none. Ask what the word's role in the
      title is — the security itself, or what another security buys, converts into or
      represents — and for the stand-in (a receipt) ask for the second document that says
      the thing itself ended. Survey every real title before and after: the list of
      exceptions is never complete, the list of real titles is.

- [ ] **Read a form's value from its own cell, not from "the first number after the label".**
      A 13D/G cover's percentage was the first "N %" within 300 characters of the row's
      caption. A row stating "0", "-0-" or "0.8" has no "%", so the search ran on: into
      nothing (an exit read as no statement — Zhaopin, Anaren, Merix), or into a footnote
      after the next row (Vale → CSN stored as an open 10.3 % holding where the row says
      0), or onto a footnote mark ("4.9 3 %" read as 3). Bound the read by the next
      label, take what opens the cell first, and say which bare values are a value (a
      decimal, a zero) and which never are (a whole number — the next row's number on an
      empty cell). A guard over the covers behind stored holdings shows only the misreads;
      the unread ones are found in a sample of statements that were NOT written (findings
      item 272).

- [ ] **A form can ask for a figure twice, and a filer answers once.** CIBC's 13G/A on Infinity Natural
      Resources leaves the cover's boxes empty and gives shares and percent in Item 4. The reader
      looked at the cover, found nothing and skipped the statement (findings item 465). Before
      "nothing stated" is believed, read the form's other place for the same figure, and tell it
      from a 0: two of the eight such schedules say 0 there, which is an exit and had left the
      older statement standing. Where several persons file together, that other place holds the
      family's total, which is nobody's own.

- [ ] **A stored number far outside what the field can hold is a reader's mistake — query
      for the absurd.** 13 holdings carried between 1 and 19 shares beside stakes of 1–100 %:
      the row's own number ("SOLE DISPOSITIVE POWER 7 REPORTING 1,010,800"), an item
      number ("See Item 4"), a percentage ("Less than 5%", "7.25% Convertible Notes") or
      the first group of digits typed apart ("1, 258 , 920"). Nobody had looked, because
      the percentage beside each was right. One query — a count below 100 on a 13D/G —
      found them all, and telling them from what IS small (a 13F position of one Berkshire
      class A share, three auction-rate preferred) took reading fifteen covers. A cell's
      value is the cell's: know what may stand before it (the row number, the side
      caption) and what is no value at all (a reference, a bound, a percentage) (findings
      item 288).
      The same query on the other field found the worse one: Mirae → Baidu at **95 %**,
      from "4. 95 %" — a typist's space inside every number of that cover. A misreading in
      one field of a document is a reason to read its other fields (findings item 290).

- [ ] **A big filer's house form is a format of its own — translate it once, at the door.**
      Fidelity's 13G cover has no captions ("Item 11: 3.945%"), so every reader of a
      cover found nothing and every FMR statement before the structured schedules was
      skipped as "no percentage" — the largest 13G filer in the graph, with no holding
      read from a form. Not one more pattern per reader: the shorthand is rewritten under
      the standard captions where the text is made plain, and every reader reads it. Look
      for it by counting what was NOT read per filer: one name behind most of the unread
      statements is a format, not noise (findings item 272).

- [ ] **A pattern for a name must not stop at a character names contain.**
      The filer's name on a filing's index page was read up to the first "(", because the
      tag after it is "(Filed by)". "Caledonia (Private) Investments Pty Ltd" has one of
      its own: no match, no filer, the statement dropped with no log line (findings item
      273) — and `re.search` would have moved on to the next co-filer's block and called
      it the filer. End a name at the delimiter itself (a tempered pattern), keep the id
      inside the same block, and test with the punctuation real names carry: brackets,
      "&amp;", commas, a slash.

- [ ] **A form type says what a filing may carry, not what it does.**
      "The newest DEF 14A or 10-K/A" was the ownership table's filing: a 10-K/A's Part III
      stands in for a proxy. A 10-K/A is also how a company corrects anything else in its
      annual report — LENSAR's Amendment No. 2 restated Item 8 for an audit report — and
      that one, newer than the proxy, became "the table": no rows, nothing filed since it,
      and the company's 54.7 % holder went with the next rebuild. 8 of the 14 issuers whose
      newest such filing was a 10-K/A had one without a table. Where a form is only
      sometimes the document, read it before it replaces an older one that is, and fall
      back to that one (findings item 298).
- [ ] **A form has sisters, and a paper on a company's list need not be the company's.**
      In a contested board election the proxy is a DEFC14A, not a DEF 14A. Eight companies'
      own tables were never read for it, and lululemon stood with one large holder of five.
      The opponent files the same form, and EDGAR lists it with the company too.
      Look which forms the filers of one document really use, and ask the index page who
      filed it (findings item 482).

- [ ] **A box on a joint statement is not every holder's box — check it against what that
      holder's own page states.** A 13G has one Item 5 tick ("5 percent or less") for the
      whole filing and one cover page per holder. Access Industries' statement on Warner
      Music ticked it for five co-filers and stated 72 % for Access; the rule "the box
      decides, never the percentage" dimmed the 72 % owner as a last report and took it out
      of the ownership sum. Of ten such holdings five were joint, four a filer's slip, one
      our misread. A filing-wide flag applies to a holder only where the holder's own
      figures do not contradict it (findings item 306).

- [ ] **A sentence a template prints is not what the filer says — find the mark that picks
      it.** T. Rowe Price's old 13G cover prints "Not Applicable." and "This statement is
      being filed to report the fact that … has ceased" one after the other, with an X
      before the line that applies. The reader took the sentence as "stated outright" and
      dimmed a 6.0 % holding of Barclays as a last report ("X Not Applicable. This statement
      …"). When a form lists alternatives, read which one is marked, and test both
      positions of the mark (findings item 308).

- [ ] **Read what a check turns away as closely as what it lets through.** Twelve of 2,800
      holders a model had read were refused, as they should be: ten had a report of their own
      and nothing was missing. The other two were Duolingo's founders, with 40.0 and 35.8 % of
      the votes. Their rows stand in the table's second part, which has the same columns and
      no headings, and "nothing over the figure speaks of votes" was true of the part, not of
      the table (2026-12-31).
