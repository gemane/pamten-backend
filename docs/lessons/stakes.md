# Lessons: Stakes, counts and percentages

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [What a percentage means](#what-a-percentage-means)
- [Counts and denominators](#counts-and-denominators)
- [Units, scaling and conversion](#units-scaling-and-conversion)
- [Plausibility and cross-checks](#plausibility-and-cross-checks)
- [Stake history](#stake-history)

## What a percentage means

- [ ] **A reported "ownership" percentage may be power, not property.** Registers of
      *beneficial* ownership (SEC 13D/G, and the UBO/PSC family) count shares a holder can
      vote OR sell, so a party to a voting agreement reports the whole pooled bloc: Altria's
      13D/A states 51.9 % of AB InBev, and 8.1 % is its own. Read the power rows (sole/shared
      voting and dispositive) and judge by their SHAPE, not by how many parties filed: votes
      beyond everything the holder can dispose of are somebody else's shares → that figure
      is the bloc's (`bloc_percent`), never `stake_percent`. Altria files alone, and the co-filer
      test alone made it AB InBev's majority owner. And never *derive* other holders'
      voting from someone's bloc: pooled votes dilute nobody; only extra votes per share
      (a dual-class issuer) do, and then only the source's own class votes say by how much.

- [ ] **One field holds one kind of percentage: ask what 100 % of it would be.** A filing
      group's percentage is of one share class, a proxy's "voting power" of all votes. Both
      went into `voting_power_pct`, right as long as companies had one class: AB InBev, the
      case the field was built on. At companies with several the panel gave TPG's founders
      54 % of the votes (the table: 93.7), Cynosure 52.6 % of Black Rock Coffee's (3.3), and
      added two groups' percentages of two classes to 115 % at Bio-Rad (findings item 378,
      2026-12-25). Nothing failed: each number was in the filing. The check that would have
      shown it, a sum over 100 %, was run for ownership only — run a plausibility check on
      every reading a user can switch to.

- [ ] **A number left out because it would count twice comes back when something can count it
      once: write down what that would be, and look again when it is built.** A filing group
      had no percentage in the ownership reading, because beside its parties' own holdings the
      same shares made 119 % of Lennar (findings item 107). Six weeks later the votes got a rule
      that counts a group once (item 378), and nobody asked whether it does the same for the
      shares. So Eve's page named Embraer's group and not its 71.9 %, and 139 companies had no
      free float, for one holder was without a number. The rule was taken over as it stood
      (findings item 394, 2027-01-01). Two things it had not needed for the votes: one report
      can stand in the list twice, as its filer's line and as the group's, and a bloc votes
      shares that belong to none of its parties. AB InBev's nine vote 52.3 % and own 39.0, so
      take what each can sell, not what they vote.

- [ ] **A form says nothing of what it does not ask for: before its number stands for a whole,
      look for what is outside of its question.** A 13D/G asks about one class of shares, and
      only about one that votes. Divided by all the shares of the company its count was shown
      as the holder's share of Zillow: 2.4 %, while the same holder's quarterly list had
      12.9 million of the class without votes, and made it 8.1 (findings item 474, 2027-01-01).
      The sum had looked better than before, since it was too small, and a check for totals
      over 100 % finds no total that is too low. Three answers have to be kept apart then: so
      many, none ("its list names none" is a 0), and nobody was asked, which is an "at least".
      And a second document may add to the first only where the two agree on what both count:
      Zazove's report on Urban One counts shares its notes may become, and its list does not.

- [ ] **"One share, one vote" is an assumption: list everybody who could say that it is
      false, and ask them all.** Where nobody stated a holder's votes the app showed its
      percentage as votes, unless the cover of the issuer's 10-Q counted two classes. Three
      others knew better. A 20-F's cover counts classes too (Baidu, and 42 more). The
      company's own ownership table names holders of a class its cover leaves out (Mobileye)
      or states votes that are other numbers (Expedia). And the holding itself says that it
      is one of a preferred, or counts shares nobody has issued yet. The sum over 100 % had
      shown five companies; the classes of 58 had not been counted. Compare two figures of
      ONE document only: a stated vote that differs from the holder's own percentage looked
      like the same sign, and at Lyft, Grove and Victory Capital, which have one class
      today, it was two days (findings item 398, 2026-12-30).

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

- [ ] **A total beside its parts is of no part, and the votes are headed in many words.**
      ThredUp's table has "Class A | Class B | Total Voting % | Total Ownership %". The last
      two took the class left of them, so BlackRock's 7.1 % of Class A, also 7.1 % of all
      shares, stood as Class B; and the reader knew the votes only as "voting power", so
      "Total Voting %" (Okta), "Percent of Votes" (Expedia) and "% of Total Vote"
      (QuantumScape) were a percent of a class and Barry Diller's 32.6 % of the votes was
      nowhere (findings item 384, 2026-12-25). List every heading that holds the word you
      match on's root ("vot") over all documents held, and sort them by hand once.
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

## Counts and denominators

- [ ] **Ownership** — `stake_percent`, `ownership_type`, and `since`/`until` where the
      source states them. Bands ("more than 25%") are common: store what is stated, do not
      invent a midpoint.

- [ ] **Store the count beside the percentage, and say whose denominator it is.** A stake
      is `shares / shares_outstanding`, and only the count belongs to the holder; the total
      moves with every issue and buy-back. Bevco's last 13D/A (2020) said 5.9 % of AB InBev;
      the same 102,862,718 shares are 5.2 % of the 2026 total. When the same source has a
      newer total for the SAME class, restate older holdings against it and record where it
      came from (`denominator_date`), never across a split (a total that moved more than
      2×), and compare share classes by what they are, not by their wording (ADSs "each
      representing one ordinary share" are the ordinary shares).
      **A split can hide inside the band that says "same shares".** The two-fold rule
      catches a split alone. Fulcrum reversed 1-for-30 and, in the same week, issued twice
      its remaining shares in a merger: the total went from 76.4 M to 51.0 M, and seven
      holders' old counts were divided by it — 13.3 % for a holder of 0.45 % (findings
      item 332). A ratio of two totals cannot tell a split with an issue from a buy-back;
      the issuer's own report can. And measure a tell-tale before trusting it: "an 8-K
      item 3.03 lies between" looked like the sign of a split and was one at 1 issuer of
      41 — it carries the rule only together with a fall no buy-back makes in a year.
      **List the source's real spellings before trusting a key that "sees through the
      wording".** The class key dropped "par value $0.001 per share" and kept "$0.001
      par value per share", so one class was two and the newest total reached half
      its holders (Semler Scientific: Citadel at 4.707 % of November's total, Capital
      Ventures at February's — findings item 242). On dev 373 keys stood for about 210
      classes. Dump the distinct values of the field, group them by the key and read
      the groups — both for spellings that still split and for lists of two
      securities a wider pattern would fold into one.
      **And do it again after the fix, on the whole field, not on the spellings the
      case showed.** Item 242 listed the par values and stopped there: "Class A Stock"
      beside "Class A Common Stock" (one large filer's wording), "Common Shares" beside
      "Common Stock" and "Ordinary Shares" beside both still split one class at 139 of
      dev's 1,200 issuers — each such statement a class of its own, restated beside
      nobody and no witness for anybody (findings item 324, 2026-12-21). A key is
      checked by counting, per issuer, the groups it makes against the classes the
      issuer has.
      **And a rule about what the same thing is called has one home.** Two functions
      named `_class_key` answered "is this the same share class": the recalculation's
      and the ownership panel's. Item 324 taught the first the words; the second kept
      "Common Shares" beside "Common Stock" as two securities, so on dev 148 of 931
      companies had one class in two sums and 57 with a single class showed no total
      at all — and it had its own par-value patterns, which left "no" of "no par
      value" and "us" of "US$0.0001" standing as a second security (findings item
      326). The words and the par value now live in `app/share_class.py`, used by
      both, and a test holds the two keys against each other. When a fix teaches one
      function a vocabulary, grep for every function with the same job (here: the
      same name) before closing it.
      **A word list that keeps growing wants another witness.** After three rounds of
      spellings "COM", "Common" and "REIT" still hid the free float of 103 companies
      with one class of shares (findings item 489). How many classes a company has, its
      own cover says, and the voting reading had asked it since item 398; the ownership
      reading beside it went on comparing the holders' words. Before you add the next
      spelling, ask who knows the answer without it.
      **The count must be the whole holding** before anything divides it again: a filer
      alone holds its sole AND its shared rows (SoftBank's Alibaba stake is 3.8 M sole
      + 627 M through subsidiaries; the sole row alone became 0.02 %) — and never
      MORE than its stated aggregate: Musk's Tesla 13G/A lists the same 699,580,882
      shares as sole AND shared, and the sum stored twice his holding. Row 9 is the
      union of the power rows; a sum above it is the same shares counted twice. Check
      that `shares ÷` its own total gives back the filed percentage, and don't
      recalculate a row where it doesn't.
      **Count and percentage are one statement — take both from the same figure.**
      The percentage of a filer alone is its aggregate's; a count added up from the
      power rows is another statement beside it. Too much (Musk) was caught by the cap;
      too little was not: every block of First Trust's joint 13G on Dolby states the
      family's 3,023,033 shares and 5.09 %, the filer's own rows 17,727 — stored as a
      5.09 % holder of 0.03 % of the shares, on 21 edges of dev (findings item 205).
      Where the percentage is split off the rows instead (a party to a voting
      agreement: Altria), the count comes off the rows by the SAME test. A joint 13D's
      party had that test for the percentage alone: 49.33 % of Mechel stood beside the
      sole row's 26 %, and the next share total would have divided that. And an aggregate
      can be the filer's typo: Hottaire's row 9 says 117,037,105 beside rows of
      16,500,000 and "5.8 % of 284,765,936 shares outstanding" — check the candidate
      counts against a total the statement STATES before choosing one; replaying the
      rule over every stored statement is what found it (1 of 4,778).
      **A number you worked out from two others cannot check them.** Where a 13D/G
      writes no class total the reader divides the count by the percent — and then
      "checked" that count ÷ total gives the filed percent, which it always does. That
      total became every holder's as soon as it was the newest: Alyeska's 6,460,099
      shares at "8.54 %" gave Strive 75.6 M shares beside two statements of the same
      day implying 89.2 M and 78.8 M, and FMR's 8.1 % read 12.58 %; Elon Musk's SpaceX
      count, which holds more than Class A, read 77.1 % of the Class A total (findings
      item 248). Mark a derived value as derived where it is made (`total_stated`), use
      it for others only when an independent second source agrees within the rounding
      of both, and compare statements by the day their numbers are AS OF, not the day
      they were filed — a class can grow 14 % between a March and a May statement
      filed a fortnight apart.
      **A field one reader works out and its sibling leaves empty switches off, without a
      word, every rule that asks for it.** The reader of structured 13D/Gs works the class
      total back from count and percent; the reader of the typed covers took it from the
      words alone, and the restatement passes over a statement without one. 249 current
      holdings stood at the percent of 2022 to 2024 beside others that were divided by
      today's class: Joby's founder at 13.56 % for 9.72 (findings item 473, met only
      because a table said 8.3 % where the page would say 6.82). When a rule begins with
      "if the record has X", count the records without X by where they come from. And
      before you fill X everywhere, ask what the old record still says: worked back for
      all, FMR's last report of 2012 would have become a share of Verisign's class of
      today. A count is good for today only as long as somebody still has to correct it.
      **A guard that reads words must read every place the words can stand.** The
      guard against counts that hold unissued shares read the cover comment of a
      structured 13D/G. Three 13Gs on Strive left the comment empty and wrote their
      warrants and options into Item 4's amount, Item 4's percent and the exhibit note
      (Alyeska: 6,417,592 of 6,460,099 shares "issuable upon exercise of warrants") —
      and were divided by the class total like shares that exist, as soon as the
      company's own count gave the class one (findings items 254, 256). On 502
      statements the comment held 35 back, the whole explanation 92. Before trusting a
      text guard, take the documents it let through and search ALL their text for its
      own words; choose what to read by what the section is about (Item 5(c) lists
      trades, not holdings), not by where the first examples had it. The typed covers
      had the same hole, and its opposite: a schedule with one filer was searched whole,
      so that State Street's on HP "spoke" of rights to acquire, in a sentence the form
      prints for everybody (item 473).
      **Ask the party that counts the thing, and ask it about the day the data is
      from.** The class total was taken from other holders' statements — each a copy of
      some report of the issuer's, or a number the holder worked out — while the issuer
      states its count to the share every quarter. Yarrow's eight holders of November
      2026 divided by eight totals between 8.5 M and 16.0 M; the 10-Q of 3 November
      counts 15,234,944 (findings item 254). Two rules came with it. An age limit on a
      reference value is measured from the day of the data it is applied to, never from
      today: "not older than 15 months" read from the clock refuses every statement of
      four years ago its own year's count (`sec_shares.SharesOverTime`). And a
      whole-company number is not a class's: Symbotic reports 604,999,625 shares
      without a class where its Class A is 131 M — take a per-class count by its
      letter, an unlabelled one only where the issuer has one class or a holder's own
      total agrees with it. The same series tells an older count from another measure:
      a holder's total that lies between the issuer's report before and the one after
      is the class's of its time, however another holder's differs.
      **A rule over "all statements of an issuer" needs all of them in one place.**
      The restatement ran at the end of each read; the table pass reads an issuer in
      two calls (filed since its table, and the older ones of the holders it names),
      so the older ones were compared among themselves and Wolfspeed's got May's
      total while the issuer's own scrape of the same filings used November's. When
      a second caller splits the input of a whole-set rule, hand the first part on
      (as read, before the rule changed it) or the result depends on who asked.
      **Words for "not yet a share" come in every form — search broadly and do less.**
      The guard for a percent that counts the filer's own convertible holdings wanted
      "assuming the conversion"; Renesas wrote "currently issuable upon conversion of
      … Notes held by", Slate Path "subject to a 9.99% beneficial ownership blocker",
      Walmart "after giving effect to the exchange of all … OpCo Units", Jane Street
      "can be acquired from warrants". Wolfspeed went to 107.6 %. A list of exact
      phrases loses to the next lawyer; a broad list of the nouns (warrant, issuable,
      convertible, blocker …) catches them, and because it understands nothing its
      only consequence may be the harmless one: leave the figure as filed. Reading the
      sentence — which shares, how many — is a job for a reader that understands it.
      **A denominator needs a date, and a count needs its class.** A total that is the
      latest value of a series the issuer stopped keeping is not its current count:
      Berkshire's plain XBRL series ended in 2011 and its last value, 941,481 Class A
      shares, turned Warren Buffett's 12 M Class B count into 1,274 %. Reject a total
      older than ~15 months before the day you divide, read the cover instead, and
      divide a class only by the count of that class — never by another's, never by
      an unclassed total on a multi-class issuer. And take a filing's *last* row per
      security, not its largest value: the rows are in order and each states the
      position after it.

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

- [ ] **Before re-dividing a count by another total, ask what the count's own total held.** A
      percent "of the class" may count what the filer alone can still acquire, in the count and
      in the total (Rule 13d-3(d)(1)): NGP's 38.7 % of Infinity Natural Resources is 9,631,441
      exchangeable units over the Class A shares plus those units. Divided by a newer Class A
      count it read 51.3 % (findings item 169). Read the statement's own explanation of its
      percent — the words, or the arithmetic (count ÷ (total + count)) — and leave such a stake
      as filed; keep its total away from other holders' counts. Where what is missing can be
      worked out, put it into the new total too. Cox counts 46 million units of Charter's
      holding company, and over the shares there are they read 40.3 % where Cox files 28.7
      (findings item 394, 2027-01-01). The missing part is the old total less the issuer's own
      count of THAT day, and no more than the holder's count: a total is larger for other
      reasons too, such as shares bought back since.

- [ ] **A sum adds only what still stands.** A total over a company's holders leaves out the
      holdings marked stale — listed, dimmed, not added: their percent is the last one stated,
      years old for some. Dick's Sporting Goods read 114.4 % with Wells Fargo's 4.87 % of 2013
      and seven more beside 89.4 % of current statements (findings item 171). What is LEFT
      (the free float) is the other way round: computed after every holder known, confirmed or
      not. Replay a change to a sum over every company of the dev database, old against new.

- [ ] **A tagged number is the one you want only on the axes you expect.** The cover's
      share-count tag is one concept, and a filer puts every share count it has under it:
      its classes, their sum, a co-registrant subsidiary's shares, the same count once more
      as a subsequent event. Read without looking at the axis, Lamar Advertising had a
      third class of 100 shares (its subsidiary's), PPL 126 M shares too many and ZKH,
      Baozun and eight more 20-F filers twice their size (findings item 329). Take a fact
      for what its context says it is — and scan every document on hand for the axes and
      members that occur before deciding which ones mean what: of 1,153 covers, 23 read
      differently.

- [ ] **A tag says what the filer filed under it, not what it counts.** Under the
      common-stock tag covers also state what is no share at all: BlackRock its
      exchangeable units and a "fully diluted" sum (324 M of 154 M shares), others their
      warrants, the general partner's units, their preferred stock. Added into the total,
      a 13F position was divided by up to twice the company — and where the cover was
      refused for such a member, USA Rare Earth's holders stayed on a count of a year
      before, 2.8 times too large (findings item 330). Sort the members that occur by
      kind before summing, and leave out only the kinds that are sure: a 20-F filer's
      preference share can be its listed equity, so it stays; 8 of 1,153 covers changed.

- [ ] **Two things under one key are added up without a word.** The counts of a cover were
      collected by the class's letter; Liberty Media had two tracking stocks, each with an A, B
      and C, and `by[letter] += count` made one class of two companies' shares (findings item
      350). Where a sum by key is meant to join parts of one thing (Visa's Class B-1 and B-2),
      say what else may share the key, and keep those apart by their names. The holder's title
      met the same slip from the other side: "Series C" was no "Class C", so it counted as
      having no class at all — an unknown word must read as unknown, not as the default.
      And FinVolution tags the sum of its two classes `CommonClassAAndClassBMember`: a
      pattern that looks for the letter found the A, and its Class A had three times its
      shares. It showed when a holder's part of the whole company came out larger than its
      part of the class (findings item 330).

- [ ] **A rule one reader learned belongs to every reader of the same number.** The
      Form 4 reader has refused to take a cover's unlettered count for "Common Stock"
      beside lettered classes since Constellation Brands' 25,733 Class 1 shares; the
      13D/G reader, written later against the same `SharesOutstanding`, took it — TPG's
      6.6 M non-voting shares for its 167 M Class A, so three of TPG's nine holders were
      never recalculated (findings item 329). When a guard is added where a shared
      structure is read, grep for its other readers.

- [ ] **A derived field follows the figure the edge states, not the one it was read
      beside.** A voting group's edge states the bloc's voting power and no stake, but
      its `ownership_type` came from the filer's own percentage: 106 of 180 group edges
      disagreed with their own figure, the Schwartz family's 97.2 % of Bio-Rad typed
      'minority' (findings item 204). When an edge drops or replaces a number, derive
      everything that depends on it again from what the edge keeps.

- [ ] **What a reader notices about a number goes onto the record with it.** The 13D/G reader
      saw in a statement's words that its count may hold warrants or notes, left the percentage
      as filed for it, and kept the remark to itself. So the holding looked like any other,
      Wolfspeed's holders made 103.5 %, and the source that knows how many shares are held, the
      manager's own quarterly list, could not be asked: nobody knew about which holdings
      (findings item 252). Keep the doubt as a field, written and replaced with the number it is
      about.
      **And that a second source has less does not say why.** A list has fewer shares than the
      statement where some are not issued yet or were sold since, and then the holder has what
      the list says. It has fewer, too, where the rest is another class or where others report
      them, and then it does not. Rule those out (one class of shares, a whole list, a
      manager whose lists carry what it reports elsewhere), and let the page say what the list
      shows, not the reason somebody would suppose.
      **And a better reading of an old paper is still of its old day.** Once a model had told how
      many of its shares a 13G of August says are issued, that count would have taken the place of
      the list of September, which had only been asked because nobody knew: 8 % of Jasper came back
      for a holder whose list has none of it (findings item 491). Compare the days before the
      sources, and after such a run every sum that rises.

- [ ] **Another source's newer figure is one only where the two agreed on an older day.** A
      manager's list of September knows more than its 13G of March if its list of March had what
      the 13G counts. Not less, for then the 13G counts options or shares listed abroad. Nor more,
      for then the list has the shares of a sister company that reports for itself: of Shoals
      Technologies BlackRock, Inc. reports 13.1 %, a unit of its own 6.6, and the one list has 19.7.
      And the two percentages have to be of one total: PG&E's cover counts 478 million shares its own
      subsidiary holds, Wix's is a year older than what its holders divide by (findings item
      493).
      **Run such a rule over all it would touch before it writes anything, and read the largest
      changes first.** Of 860 figures the ten that moved most were looked up, and six were wrong.
      Then again after each guard, for what that one keeps out: the last of them held back 26 right
      ones, whose reports say "Common Stock" at a company that counts its classes by letters.

## Units, scaling and conversion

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

## Plausibility and cross-checks

- [ ] **A plausibility bound at the writer.** A stake above 100 %, or a count above the
      denominator it was divided by, is a parser error, not a fact: refuse the row, log it
      with the source URL, and count such refusals in the quality report. The 1,274 %
      stake above was stored without complaint and found by a reader's eye months later.
      (Not yet implemented in `sec_writer` as of 2026-10-10 — the item stands as the rule
      for every writer, and as the open task. Implemented for GLEIF's stated shares on
      2026-10-13: `gleif_rr._stake` refuses a figure outside (0, 100] — 284 of 49,527 on
      the golden copy — and the import counts them `implausible`.)

- [ ] **Cross-check a filer-typed number against its neighbours on the same form.**
      A filer can type one field's value into another: MUFG put its 24.12 % into the
      sole power rows, and the reader stored 24 shares of Morgan Stanley beside an
      aggregate of 380 million on the same cover (findings item 192). When a form
      states the same fact twice (rows and aggregate, count and percent), a value
      that equals ANOTHER field and contradicts its twin is the typo, not the fact.

- [ ] **A count beside a percentage says of how many: hold that against what there is.** A
      table in a company's report need not be about the company's own shares.
      AllianceBernstein Holding's prints who owns the partnership it has a third of, and
      Equitable's "68.3 %" reads like any other row. Its 202 million units give it away: 68.3 %
      of 296 million, and the company has 92. Let the smallest count of a row speak, for a
      larger one may be of a second class, and see which right rows the check refuses before it
      goes in: the first version took the largest and refused one.

- [ ] **A number derived from two documents is stored beside the source's, with its own
      conditions — and the guard is the whole database, read by hand where it surprises.**
      The share of the whole company (findings item 176) divides a holder's count by the
      issuer's cover counts. The first rule passed its tests and the three companies it was
      built for; the dry run over dev then showed what no fixture had: Berkshire's Class A
      is 1,500 Class B (adding share counts is only right for equal classes), a 2021
      statement about a shell company slipped through the split test by coincidence
      (stale holdings are left out now; a statement in force did the same after Urban One
      had made one share of ten, until the issuer's count of its day was asked where a
      base fits none of today's), and three companies whose cover "looked wrong"
      against old statements had a share count that had moved five-fold or more since. List every value above the filed one and every holding
      left without a value, and explain each before the PR.

- [ ] **Whether a company has several classes is asked of the company, not of its holders.**
      The share of the whole company was worked out where a holder's title named a class.
      Expedia's, ADT's and Viking's holders write "Common Stock" beside a second class on the
      cover, and Norges Bank's 5.5 % "Common Stock" of Liberty Media is 5.5 % of its small
      Series A, 0.5 % of the company. The issuer's own table and the kind of report it files
      say it for every holder at once (findings item 330).

- [ ] **A group of filers left out for one reason is a list of cases, not an answer.** 20-F
      filers were left out because "holders count depositary shares, the cover counts
      shares". Of 46 current statements only one could not be told apart that way: each
      carries its own base, the total its percentage was of, and that is near the one count
      or the other. What did stop some was something else, classes that do not share alike,
      and only the report's text says it. Work the reason through on every case before it
      becomes a rule, and where a number cannot be made comparable, say what it is of: 24.3 %
      "of Class B" (findings item 330).

## Stake history

- [ ] **Run it once on dev and read what it wrote to `StakeHistory`.** The 28 → 20 → 28 flap
      ([time travel](time.md#time-travel)) passed every unit test, mutant and integration test; the first real run on dev
      showed it as three history rows for one holder in one run. After a new source's
      first run, list its rows (`SELECT FROM StakeHistory WHERE source_id = …`): more
      than one row per pair from one run, or a `previous_percent` that equals an older
      row's figure, is the writer stating a holding twice. Fix the writer; the rows are
      then deleted and the source re-run (the delete is a dev write — the user's word).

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
      It goes for the figure too: a pass that leaves out what the graph holds already left
      92 holdings as their holder's scrape had written them, beside holders divided by
      today's total (findings item 480). "We have it" is not "we have read it our way".
      Reading it again has to give what the first writer gave, in every shape of it. A joint
      report read from the issuer's side is its group's, and four holders lost their percentage.
      The test had shown it: it passed only with "sole power" in place of the usual shared one,
      and that was taken for the test's own matter. An odd setting a test needs is a case.
      And a number we derived is marked as such (`restated`): the timeline told 9
      "reached / dropped below 5 %" events no holder had filed.
      Group what is shown by the key the calculation used, not by the source's
      wording: the recalculation compared classes by `_class_key`, the timeline
      row by each cover's text, and one total stood two or three times (690
      entries for 541 totals — findings item 216).
      A record can change without stating the thing the history is of. Beside a 13D/G that
      stands, the claim of the company's table holds the votes alone; when the table took the
      statement's place, its percentage was "the first change" of that claim, and the step
      began with an empty number. Of 63 such steps on a copy of dev 29 lacked the number of
      before or the class, and a past date would have read 4.7 % of Okta's Class A as Class B.
      The tests had begun without that claim (findings item 481). So ask of a write what it
      states, and let every row say what its number is of.

- [ ] **A number we recalculated does not replace the number the source stated — it stands
      beside it.** A 13D/G's percent is re-divided by the class's newest total, and the
      edge kept only the result. Every rule that asks "what did the holder report?" then
      read our arithmetic instead: the issuer's table lists who reported more than 5 %,
      and a holder who filed 4.9 % was closed as "not in the table" because a buyback
      had since made the same shares 5.45 % (Morgan Stanley on Teleflex; five such
      holdings on dev, two of them statements of 2012 and 2014 — findings item 250).
      The stake history had the filed figure, but only for holdings whose change it
      recorded (1,596 of 3,354 recalculated edges). Store the stated value on the same
      record as the derived one (`filed_stake_percent`), and let a rule about what was
      reported read that.
      And when two readings of one figure exist, a rule that needs certainty asks both:
      judged by the filed percent alone, the same pass then closed three holdings that
      filed 5.1–6.1 % and hold under 5 % of today's shares (findings item 265).
      A figure with a property of its own is a third reading: a 13D group states its
      percentage in `bloc_percent`, the rule looked at the two others, found none and took
      "no percent" for "may be over 5 %" — 38 groups under 5 % stood as ended (findings
      item 397). The pass that asks an issuer for its classes looked for holdings with
      `shares` the same way, and a group's count is `voting_shares`: Tradeweb's four classes
      counted as one (findings item 400). The stated value beside the derived one was left
      out for the group too: QXO's read 27.58 % for the 35.9 it filed, without a word, and
      the page's *As filed* line named our own number at 183 holders (findings item 391). And
      what was known of the filer's count, that not one of CD&R's 21,231,422 shares of Columbus
      McKinnon is issued, was never said of the group's: when its figure came into the sums
      (item 394), 42.5 % of nothing came with it (findings item 491). When a value moves to a
      new property, search for every rule that reads the old one.

- [ ] **Ask what a percentage is a percentage OF before adding it to anything.**
      A 13D/G is filed on a class of securities, and the registrant is only who issued
      it: 47.4 % of one ETF of an umbrella trust, 76.84 % of a closed-end fund's
      preferred shares, 5.28 % of a bank's note series were each stored as a stake in
      the registrant (findings item 239). The class title says which — store that
      (`security_kind`) beside the figure, show it, and keep such a holding out of every
      sum. When a title cannot tell, leave it: the wrong mark removes a real owner.

- [ ] **A bound is not a figure: store what kind of number the source states.**
      "Less than 5%" on a closing 13G/A was read as 5.0 and stored as a holding of
      exactly 5 % — at the disclosure line, so under it for no rule: no drop on the
      timeline, and a holder the issuer's table "contradicted" eleven years later
      (findings item 291). Dropping the number would have kept the older, higher one.
      Keep the number, store beside it that it is a ceiling (`stake_is_upper_bound`), and
      make every comparison and every sum ask. The same goes for any "at least", "up to"
      or "approximately" a source writes: decide what it is before it becomes a float.

- [ ] **A figure worked out across an event the source did not know of: say the event,
      beside the figure.** A holder's percent re-divided by a newer share count is right
      while the count drifts, and an estimate once it jumps: Skyworks' count rose 56 %
      when it merged with Qorvo, and a holder of both companies — which received shares —
      read 4.5 % where it holds about 8.5 (findings items 257, 309). Back-test before
      deciding: not recalculating was worse (38 of 48 holders' next statements lay nearer
      the recalculated number). What the reader needs is the dated fact that explains the
      jump, from the source that states it (the issuer's 8-K Item 2.01, the Form 425's
      index for the other party) — placed beside the figure, never worded as its cause.
      And join two index facts by something the document itself says (the 8-K names the
      other party), not by their dates: a company closes a cash purchase in the month
      its share merger is pending.
- [ ] **A limit set from one band's evidence says nothing about the band below it:
      test that band before defending the limit.** The rise told on the timeline began
      at a quarter, and "below it the recalculated percent is simply right" was said
      without a test. The back-test of 10–25 % (21 holders) showed the opposite: the
      recalculated number was nearer the next filed one for 11 and the filed one for 10,
      against 38 and 10 above a quarter — a holder's own trading outweighs a small rise.
      And 13 holdings had fallen under 5 % in that band with nothing said. The limit
      is a tenth since (findings item 257, 2026-12-20).
- [ ] **A ratio of two percentages is only as exact as the coarser of them: before a
      ratio crosses a limit, ask whether rounding alone could carry it there.** The rise
      of a share total was read off filed ÷ recalculated. A holder that filed "0.1 %" and
      is recalculated to 0.0718 % gave "+ 39 %" — the count had moved 3 %, and the filed
      number allowed anything from 0.05 to 0.15. 25 of the 113 risen issuers on dev were
      risen inside that rounding alone, and the deals pass asked EDGAR about each. Judge
      the pair at the end of its rounding band that speaks against the claim; tell the
      best estimate only once the claim stands there (findings item 317).
- [ ] **A back-test on the cases at hand is a pilot, not a verdict: when the sample is a
      handful, widen it to the whole source before deciding either way.** The merger
      estimate was tested on dev's own mergers first — six holders — and came out no
      better than the recalculation (median 1.61 points against 1.15). EDGAR-wide, 48
      holders in 37 mergers, it was twice as near (1.03 against 1.96) and the
      recalculation lay below the next filed percent for 45 of 48. Then split what
      error is left by its parts before explaining it: here the holder's own trading
      (1.09 points) against the share total (0.04) — not the deal's terms, which five
      8-Ks read at random all state as a fixed ratio. And store an estimate as an
      estimate, beside the number it adjusts, with what it stands on (findings item
      309, 2026-12-20).
- [ ] **A filing's two numbers about one thing are a check on each other — but the third
      number that judges them can be the wrong one: take two witnesses, and measure the
      whole population before trusting the rule.** A 13D/G states a share count and a
      percent; the issuer states how many shares there are. 'Link Co' filed 1 share of
      Kraft Heinz as 10 %, a pension fund its count a thousand times too high, a founder
      34 M of 13 M shares as "0.7 %", an adviser the percent in the count's box — each
      stored as a holder like any other. The plan was "mark what is a thousand times off
      the issuer's count". Run over all 4,348 holdings with such a count, that marked 21
      at twenty-fold, and 13 of them were right: the *issuer's* count was the odd number
      (Lamar read as 100 shares, Constellation as 26,197, AuthenTec in thousands). What
      told them apart is whether any second holder agrees with the issuer. And the line
      came from the data, not from a round number: the worst holding that is right lies
      32-fold off, the mildest slip 351-fold — "a thousand" would have missed two of the
      four. The filing does not say which number is the slip, so neither is corrected
      and nothing is dropped: the holding is marked (`count_contradicts_percent`), shown
      as filed with a hint, and left out of every sum (findings item 289, 2026-12-21).
- [ ] **A reader that finds every figure also finds those that are no stake: test what is
      made of an answer, not only whether the answer is right.** A model read 651
      ownership tables and pointed at the right cells. Written as they were, they would
      have put up two founders with 50 % of IREN for one voting share each (3.22 % is
      right), a trust's 24 % on Coinbase's founder, Reddit's votes at 141 % and Constellation's
      officers with up to 48 % of a class they own no share of. "The largest percentage is the
      stake" had only been safe because our own reader missed those lines. So before
      a better reader's output is used, run it through the writer on a copy of the graph and
      look at every holding that changes; count each new rule over all stored answers, where it
      has to hit the rows it was made for and no other (findings item 487, 2026-12-31).
- [ ] **Bring a figure up to date only as long as somebody vouches for its other half.** A
      holder's count over today's share total is today's stake only while the holder would
      have had to correct the count. The rule for 13D/Gs went over every statement with a
      count, last reports and ten-year-old ones too: 4.6 % of Verisign, reported for 2013 by
      a holder long gone, stood as 7.07 %, a number in no filing. Dimming such a holding was
      no help, for the page still showed the wrong number in grey. Where nobody vouches any
      more, show what was stated, and when (2027-01-01).
