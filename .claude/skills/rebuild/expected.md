# What the next rebuild is expected to change

Step 5 of the rebuild reads this beside the diff. It is written anew with each round: every finding
built since the last rebuild, with what it should look like in the new data. Something here that did
not happen, and something that happened and is not here, are the two things to look for.

**Round of 2026-12-31**, compared with the records of 2026-12-30 (`~/.cache/rebuild-2026-12-30/`).
The numbers are of a copy of dev of that day, on which the code of the round was run.

## The log, the time, the counts

- **The first load takes longer**: about 40 minutes more in `write-table-statements` and the table pass,
  which now read the last ownership table of companies that are gone and of those whose holders were
  asked for under another company (findings items 444, 483).
- **`write-table-statements` prints one line more** and takes 15 to 20 minutes longer: "747 more at the 195 companies that have no
  ownership table, of the statements that speak for today", and a line per company "… it has no ownership table, and their 13D/G speak
  for today" (findings item 492). `close-absent-from-table` says the same only for a company whose index of filers was lost in the first step.
- **One finishing step more**, `mark-own-lists`, right after `mark-stale`: what the holders' own quarterly
  lists (Form 13F) say. The first run reads about 3,000 documents and takes half an hour, a later one 13 to
  18 minutes. It prints three lines:
  - the holdings whose last report has run out: about 2,020 asked, 1,049 named on the newest list (726 of them with a
    figure of today, 323 with the report's own), 221 ended, 750 left as earlier reports;
  - the other class of companies with two that are traded: 13 companies, 43 holdings;
  - the holdings whose 13D/G may count shares still to be issued and whose holder has fewer: 35 at 24 companies.
- `mark-stale` says how many holdings state the percentage reported then (about 900).
- `mark-company-shares` prints "N changed by another 13D/G of the holder, about a second class" (13), asks EDGAR's
  index about 180 times more and the filer record of every company that may file 20-Fs (about 1,000 more).
- The table pass has three new lines: how many rows of a table stand in the place of "a 13D/G that speaks for today no
  more, or is on another class" (about 64), "N not written — its DEF 14A of … gives their part of another security than
  its own shares" (one, AllianceBernstein Holding), and "… in a joint report" beside "reported by the holder's parent".
- `close-ended-classes` closes fewer than last time: `write-table-statements` no longer opens what it had closed
  (item 478). The end state is the same.
- In the snapshot: `owns_company_share` about 1,125 set (628 before), 62 "at least", 48 with another class, 13 of them by a second
  13D/G. New are `owns_own_list` (about 1,049 named, 726 with a figure, 39 "at least") and `owns_counts_unissued` (about 672 set, 35
  of them issued by a list).
- **Field by field**: nearly every StakeHistory row is new with `share_class`, and every group's holding with `shares`.

## What the page shows otherwise

### Reports that are too old for today (items 283, 480 and the last reports)

- No dimmed 13D/G holding has a `filed_stake_percent`: a report that stands for today no more shows what it
  stated (898 did not: Lone Pine → Verisign 4.6, not 7.07; Polen → Paycom 4.92). About 61 recalculated history
  rows are gone with it, and the issuers whose share total rose by a tenth go from 119 to about 71, so `sec_deals` and
  the estimates are fewer.
- A holding that ended keeps its figure as well (480): MasterBrand ← the old BlackRock 16.2 (was 10.10), Bancorp 14.6
  (19.62), Williams-Sonoma 10.4 (5.64), Nurix 10.2 (5.51), Yelp 18.1 (22.75), ScanSource 18.4 (22.80), Boeing 6.1 (4.63). About 285
  history rows dated after an end are gone.
- What a holder's own list says stands beside such a report (`own_list_*`): SoftBank → VTEX 21.86 % (20.2 in 2021),
  Glencore → Century Aluminum 29.99, UBS → TAL 3.51. Lone Pine has neither Verisign nor Domino's any more: ended
  `not_in_own_list`, `until_source_url` the first list without them.
- 481: 64 rows of companies' own ownership tables at 52 companies, 58 of them in the place of a dimmed report: Exor → CNH 29.6, Marcus →
  Marcus & Millichap 39.4, Lorberbaum → Mohawk 16.5, Todd McKinnon → Okta 84.7 of Class B (3.72 of the company), Larry Page →
  Alphabet 46.5 of Class B (3.17), Artisan → Arch 7.0, Google → Planet Labs 10.59. Left: a last report filed SINCE the
  table (Weatherford → Black Rock Coffee Bar, Keck → StepStone, Malone → Liberty Media).
- On a past date after 2026-09-30 State Street → Berkshire reads 5.5, not 4.99.

### What a percentage is of (items 330, 363, 474, 375, 394, 489)

- Foreign companies like US ones (330): Cheetah 31.9 → 15.18, Oddity 21.2 → 12.74, Inter & Co 18.47 → 13.71, Afya ← Bertelsmann
  72.27 → 62.59, Futu 29.0 → 22.06, Sea 20.3 → 17.06, iQIYI ← Baidu 50.57 → 45.14, FinVolution ← Susquehanna 13.5 → 6.79,
  Televisa ← Azcárraga 8.74 → 9.96. `share_classes` is new on 24 companies. Nine lose their total of the votes (Bladex,
  Cemex, Ferrari, Televisa, Grifols, Inter & Co, FEMSA, Sunrise, Viking), for nobody states them.
- Both classes counted (474): Capital World → Zillow 2.39 → 8.09, Caledonia → Zillow 4.29 → 13.41, Independent Franchise → Zillow
  1.63 → 8.78, BlackRock → Fox 2.71 → 7.06, → Alphabet 2.89 → 5.87, Berkshire → Liberty Live 5.42 → 16.93. A holder without a list has "at least" its
  figure (`company_partial`).
- The second schedule of a holder (375): 13 rows of `other_classes` with a `form`. Four holders have their second class from nowhere
  else: Malone at Liberty Live (1.0 % of the Series A, 97.4 % of the Series B) and at Liberty Global, Franklin Templeton at Clarion Partners
  Real Estate Income Fund and at Franklin BSP Lending Fund.
- A joint 13D's line counts in the normal view (394, 489): `shares` on all ~290 groups' holdings; AB InBev's group 39.02 % beside 52.3 % of
  the votes, Laureate 10.66 (12.1), Royalty Pharma 17.01 (18.7), Charter ← Cox 28.74. 139 companies more with a free float by it, 103 by 489.
- Classes that are not worth the same: Biglari's holders have no share of the company any more (its report says that a Class B share is a
  fifth of one of Class A): "of unequal weight" are six, Berkshire, Biglari, Grifols, Nebius, Sunrise, Wise.
- `company_percent` is gone at Zazove → Urban One (its count is from before one share stood for ten; 16.19 % were shown) and at a 13G on
  Charter's preferred stock.
- 59 rows of companies' own tables that state a part of a class have a share of the company.
- Totals and free floats of the 949 companies with holders, in the normal view: 140 get a total and 292 a free float; ten lose their total: Astronics
  (Dimensional's last report is of a class nobody can name) and Biglari, and, because all that is left is of ONE class, Mechel, Mobileye, Sunrise, Fang,
  Cerebras, Lilium, Grifols and Wise. 26 lose the free float, most for a dimmed holder of one class (Baozun, NIO, Weibo, Expedia …). Another company that loses one
  is to be looked at: two mistakes of this round were found that way. New York Times at least 48.6, QuantumScape 4.6, Restaurant Brands 57.7, LENSAR 73.7.
- Divided by today's shares although the holder's own scrape wrote them (480, second part): 38 holdings, among them Kraft Heinz ← Berkshire
  27.49, Wealthfront ← Tiger Global 10.10, Clarivate ← Exor 10.53, Nasdaq ← Investor AB 10.48, Deere ← Cascade 7.32, Ecolab ← Cascade 11.00, First
  Citizens ← Harris 8.99. As filed stay Skillsoft ← Naspers 43.2, NET Power ← Occidental 72.9, Seres ← Nestlé 14.29, Cronos ← Altria 41.0.

### How many of the shares are issued (item 252)

34 holdings at 23 companies have `held_day`: Occidental ← Berkshire 32.7 reported and 26.5 held, Allogene ← Pfizer 9.0 and 6.4, Immunic's Janus, Commodore
and Deep Track 0, Wolfspeed ← Jane Street 5.1 and 1.6, Achieve ← Janus 2.5, Logos 6.3, Paradigm 4.5. Over 100 % of the shares stay
three companies, Wolfspeed 106.7 (three last reports count again), Avere 124.5 and Fulcrum 119.8, and of the votes Pagaya 125.9 beside them.
Immunic is off both lists (77.5).

### One report, one line (items 385, 394, 427)

- A joint 13G shows its largest figure (385), filed line → report: Procore ← ICONIQ III 0.7 → 9.4, Netskope ← ICONIQ II 2.6 → 21.5 and Lightspeed IX 5.0 →
  8.0, Medline ← Hellman & Friedman 6.4 → 16.0, Freshworks ← CapitalG 3.1 → 8.4, GCM Grosvenor ← CF Finance 4.7 → 10.3, Foghorn ← Biotechnology Value Fund
  7.6 → 14.3; Manulife new at First Watch (6.17), Veeco (4.15) and Mobileye (4.21).
- Ended by a newer report of the same family, `reported_by_co_filer`: Agios ← Farallon Capital Partners 2026-06-30, Cable One ← Burgundy 2026-02-12, CytomX ←
  Seven Fleet 2026-03-31, NovaGold ← Exor 2026-09-30 and Paulson & Co. 2026-12-01, ZoomInfo ← Okumus 2026-06-30 and ten more. Corrected ends: DaVita ←
  Peninsula 2010-12-31, Valaris ← Exor 2026-06-30. The exits of Cruden at Fox and News Corp, AltC at Oklo, Viola at Pagaya stay exits.
- The signers of a joint 13D that says more than its filer's line are a "Joint filing" (394): 13 current ones, FEMSA 14.0, Otter Tail 7.1, two Western
  Asset funds 24.1 and 23.4, Canadian National 9.3, Ecolab 12.6, Deere 8.77, Fox ← Cruden 2 38.7 of Class B, Ferrari 31.96 (Exor's 21.3 beside it "not
  added"), Ads-Tec ← Bosch 21.44, Upstream Bio 10.7, OneWater 10.9, Mechel; the 14th, Better Home 6.3, ends 2026-08-28. Mechel has two family reports, 49.33 and
  21.64, and the one of 2014 is gone. Newly read totals: Hyatt 6.92 and 1.33, Q32 Bio 11.5.

### More holders (items 444, 482, 483, 484, 485, 488, 479, 492)

- 444 and 483: about 1,150 holdings more at 218 companies and none gone (the finished code on a copy of the graph of 2026-12-30): 642 `class_ended`, 99 ended
  by the holder's own word, 28 `reported_by_parent`, 204 open, 170 dimmed. About 430 companies, 115 persons and 50 filing groups more come with them.
  American Woodmark: BlackRock 14.92 and Cooke & Bieler 1.8 `class_ended`, Vanguard 8.69 and AllianceBernstein 5.7 by their own word. Twitter: Vanguard 10.29,
  Morgan Stanley 8.4, BlackRock Finance 6.5 and Dorsey 2.4 `class_ended`, Musk 9.6 and Alwaleed 4.6 by their own word. Comcast has BlackRock 7.4, Vanguard
  Capital Management 7.6 and State Street 5.26, all open; Celanese, Klaviyo, Chewy, Millrose, MSCI, Teledyne, Mosaic and Hain Celestial have the holders of
  their own table. Office Properties Income Trust and UTStarcom keep the one holder they have: they go on, and their last table is old.
  The duplicate check joins 15 people of these statements with the entries they had; David A. Tepper stays twice, for the two share no company.
- 482 (a proxy of somebody else's contest): lululemon has BlackRock 5.81, Vanguard Capital Management 7.58, Susquehanna 5.7, "Joint filing · Dennis J. Wilson and
  8 affiliates" and FMR 3.86 (dimmed) beside Capital World; Vail's Capital World (12.1) ends 2026-10-30 `not_in_issuer_table`.
- 484: Sysco's five holders are current again until 2027-02-20 (Yacktman, both Vanguard companies, BlackRock, State Street).
- 485: Vanguard Capital Management 6.87 % on BlackRock's page; Marsico → Jefferies Group ends 2013-03-01 `class_ended`; W. R. Berkley's group stays as it is.
- 488: AXA Financial → SPDR Series Trust 5.8 is `fund_series`; no Segall Bryant & Hamill at BlackRock.
- 479: Apple has BlackRock, Inc. 7.1 % (its proxy of 2026-01-08) and BlackRock Finance's ended `reported_by_parent`; DaVita's trust (7.26) ended 2026-04-22,
  Mentari's YA II PN (9.99) 2025-11-03.
- 492: a company that goes on without an ownership table (195, of them 146 foreign ones) has the holders whose own 13D/G speaks for today: 747
  holdings more at 163 companies, 578 of them in force, 123 last reports (dimmed), 46 ended by a later step of the same run (24 by the holder's own
  list, 22 as reported by a parent). About 460 companies, 194 persons and 107 filing groups come with them, and 39 companies have a total for the first
  time. Hess Midstream and BBB Foods 12 and 13 holders where one stood, Globant 11, MakeMyTrip 11, Inventiva 13, HUYA 6, Alliancebernstein L.P. 2. None are on a number
  that nobody reports under any more: LIBERTY MEDIA CORPORATION (sec:0000869614), CONCENTRIX CORP (sec:0001052648), Ctrip.com (sec:0001788956).
  **Over 100 % now as well**, each with the page's note, and no finding of this item (item 496 has the causes): Hess Midstream 113.8, Stevanato Group 136.4, Amer
  Sports 112.0, Bending Spoons 105.3, Goodvision AI 104.3, Ads-Tec Energy 104.0.

### An address in another script (item 494)

About 81 companies have an address in Chinese, Japanese, Korean or Cyrillic letters. 70 of them get `hq_address_latin` and 62 `address_latin`, 60 and 52 also the city
(`hq_city_latin`, `reg_city_latin`), from GLEIF alone. Baidu: "Baidu Campus, No. 10, Shangdi 10th Street, Haidian District, Beijing, 100085, CN" beside `hq_address`, which
stays as it is, with the pin. Eleven have none at GLEIF and keep the one line: Chugai, GungHo, two BlackRock companies and 株式会社アーヴァートジャパン in Japan, eFront, Rolls-Royce
Solutions Japan, Luckin Coffee, H World, Adani Shanghai and AC Management. No company whose own address is in Latin letters has one of the four fields.

### Posts and votes read by a model (items 463, 486, 487)

The paid answers of 2026-12-31 (479 announcements, 651 tables) are in the bucket and show for the first time; no model is asked.

- `read_by_model` on holdings and claims: 97 rows at 67 companies, e.g. KKR → KKR Real Estate Finance Trust 15.6, Miller Value Partners → USA TODAY 5.2, 90.3 % of the
  votes for EchoStar's group and 85.1 for Dolby's, Duolingo's Luis von Ahn 40.0 and Severin Hacker 35.8 % of the votes, Lemonis → Camping World 82.6 % of Class B.
  None of the 15 wrong ones (487).
- `until_read_by_model` on 16 posts: Valvoline's Dione Sturgeon "Chief Accounting Officer" until 2026-03-06, GitLab's James Shen "Interim CFO" until
  2026-01-15 (486), Toast's Elena Gomez President and CFO until 2026-12-31, Apple's Arthur D. Levinson chairman until 2026-09-01 …
- LifeStance's Kenneth Burdick gave up the chair, not the seat: still a director.

### Without a number

- Typed statements without a day of event have one (32 of 88), so Squarespace ← Vanguard 8.25 % ends with its class on 2024-10-17.
- Counts without a percentage at a joint 13D's parties: Zyuzin → Mechel 205,335,808, Nazar M. Khan → TeraWulf 27,958,151, Franklin Templeton → Clarion 28,909,241.
- Berkshire's 13F holders by their newest quarter: Royal Bank of Canada 8,713,304 shares, Second Line Capital 4,620, Advus 1,462, P.A.W. 3, as of
  2026-09-30 and not dimmed; Weiss and Norges Bank stay `13f_not_confirmed`.
- No person's name has a footnote's mark or an open bracket behind it: sec:0001034116 → Univision (4.4 %, ended 2007-03-29) had "(1".
- AllianceBernstein Holding has no holder with 68.3 %: that row of its table is about its operating partnership.
- Fritz Prinz → QuantumScape 23.3 % of Class B, 9.1 % of the votes ("Prof. Dr." is a title). The Linonia Partnership → Liberty Media 8.8 % of the Series A,
  0.84 % of the company: that table names the series by their trading symbols.

## The contradictions

The kit has nine rules more. On the records of 2026-12-30 they find 294 history rows after an end (480), 154 and 11 joint 13Gs by another signer's number (385); afterwards
none of the first and the last, at most two of the second. The new rules about the lists (two), the other classes (two) and the issued shares (two) should find nothing. "open seat at over 95" has four cases more, for the
year has changed (Morris Chang, Ozires Silva, and Rupert Murdoch twice, all born in 1931), and "shares by the total are not the
percentage" four more with the holders of 444: three at McClatchy and Maveron at zulily, ended holdings of companies with two classes, stated so by the holders.
Two more with those of 492, both of a class over the count of all classes: Oran Holtzman → Oddity Tech (24.3) and Xiaomi → iQIYI (8.8).
