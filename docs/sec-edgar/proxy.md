# SEC EDGAR: The proxy statement — DEF 14A

Part of [the SEC EDGAR scraper notes](../sec_edgar_scraper.md) — voting power, the ownership table's holders, its footnotes, and the table read a second time by a model.

- [Voting power — the proxy statement (DEF 14A)](#voting-power--the-proxy-statement-def-14a)
  - [What `/write` records](#what-write-records)
  - [Finding the company and its filing](#finding-the-company-and-its-filing)
  - [The table is read as a grid](#the-table-is-read-as-a-grid)
    - [What is an owner row, and what is not](#what-is-an-owner-row-and-what-is-not)
    - [Why a grid](#why-a-grid)
- [The table's 5 % holders — owners no statement names (findings item 86)](#the-tables-5--holders--owners-no-statement-names-findings-item-86)
  - [Where it runs](#where-it-runs)
  - [What is read](#what-is-read)
    - [The stake is the largest stated class percent, with its class](#the-stake-is-the-largest-stated-class-percent-with-its-class)
    - [A preferred class beside common stock is not the stake](#a-preferred-class-beside-common-stock-is-not-the-stake)
    - [A total over every class is a security of its own](#a-total-over-every-class-is-a-security-of-its-own)
    - [A column per security names every row's class](#a-column-per-security-names-every-rows-class)
    - [What a percent column is a percent OF](#what-a-percent-column-is-a-percent-of)
    - [A class named per row](#a-class-named-per-row)
    - [A percent that is no stake](#a-percent-that-is-no-stake)
    - [Where the header does not say it, the cells do](#where-the-header-does-not-say-it-the-cells-do)
    - [The row's name ends where its address begins](#the-rows-name-ends-where-its-address-begins)
    - [A footnote's mark is no part of the name](#a-footnotes-mark-is-no-part-of-the-name)
    - [What goes on the edge](#what-goes-on-the-edge)
    - [The day the table speaks for](#the-day-the-table-speaks-for)
  - [Which rows are written](#which-rows-are-written)
    - [Over a statement that speaks for today no more](#over-a-statement-that-speaks-for-today-no-more)
  - [Which rows are not written](#which-rows-are-not-written)
    - [A row under 5 %](#a-row-under-5-)
    - [A registered fund's table](#a-registered-funds-table)
    - [A block several rows share](#a-block-several-rows-share)
    - [A part of another security than the company's shares](#a-part-of-another-security-than-the-companys-shares)
    - [A pair a 13D/G statement speaks for](#a-pair-a-13dg-statement-speaks-for)
    - [A holder those statements name otherwise](#a-holder-those-statements-name-otherwise)
    - [A holder that left after the table](#a-holder-that-left-after-the-table)
    - [A holder whose newest statement is an exit](#a-holder-whose-newest-statement-is-an-exit)
  - [The statements the table pass reads first](#the-statements-the-table-pass-reads-first)
    - [The statements filed since the table](#the-statements-filed-since-the-table)
    - [A table holder's own statement comes first](#a-table-holders-own-statement-comes-first)
    - [A company without a table](#a-company-without-a-table)
  - [Precedence, and the end](#precedence-and-the-end)
  - [When a request was lost](#when-a-request-was-lost)
    - [Not after a scrape that lost its owners](#not-after-a-scrape-that-lost-its-owners)
    - [A holder nobody looked up is not a holder EDGAR does not know](#a-holder-nobody-looked-up-is-not-a-holder-edgar-does-not-know)
  - [Measured on the scrape targets](#measured-on-the-scrape-targets)
- [The table's footnotes — kept, and read by a model (`proxy_footnotes.py`)](#the-tables-footnotes--kept-and-read-by-a-model-proxy_footnotespy)
  - [The four locks](#the-four-locks)
    - [1. The model proposes, code checks](#1-the-model-proposes-code-checks)
    - [2. A minimum model](#2-a-minimum-model)
    - [3. Nothing is asked twice, and nothing is asked by a scrape](#3-nothing-is-asked-twice-and-nothing-is-asked-by-a-scrape)
    - [4. A token budget](#4-a-token-budget)
  - [A relation's grade and extent](#a-relations-grade-and-extent)
  - [Measured](#measured)
  - [What is sent](#what-is-sent)
  - [What the answers do](#what-the-answers-do)
    - [Only `full` and `same_block` relations are applied](#only-full-and-same_block-relations-are-applied)
    - [A row is an owner by a strict match only](#a-row-is-an-owner-by-a-strict-match-only)
    - [The nearest owner above](#the-nearest-owner-above)
    - [A mark no longer true comes off](#a-mark-no-longer-true-comes-off)
    - [The stake stays as filed](#the-stake-stays-as-filed)
  - [The same shares in several holders' own statements](#the-same-shares-in-several-holders-own-statements)
    - [Which companies are looked at](#which-companies-are-looked-at)
    - [What is sent to the model](#what-is-sent-to-the-model)
    - [The check](#the-check)
    - [The record](#the-record)
    - [What the statement answers do](#what-the-statement-answers-do)
- [The table read a second time, by a model (`second_reader.py`)](#the-table-read-a-second-time-by-a-model-second_readerpy)
  - [The model points, code reads](#the-model-points-code-reads)
  - [What is checked](#what-is-checked)
  - [Two readings made one](#two-readings-made-one)
  - [What the second reader does not do](#what-the-second-reader-does-not-do)
  - [Asked by hand, in batches](#asked-by-hand-in-batches)
  - [Measured on 100 tables](#measured-on-100-tables)

---

## Voting power — the proxy statement (DEF 14A)

`app/scraper/proxy_statement.py` reads the "Security Ownership of Certain Beneficial
Owners and Management" table of a company's latest DEF 14A.

It is the one SEC document that states each person's share of the **votes** across share
classes: Page 27.4 % and Brin 25.3 % of Alphabet's, Zuckerberg 60.8 % of Meta's, Buffett
30.2 % of Berkshire's — numbers a Form 4 (shares per class) or a 13D/G (a group's bloc)
never give.

Manual only: `POST /scraper/proxy-statement/run` reads, `/write` records it.

### What `/write` records

`proxy_write.py`, findings item 46.

For every owner with a figure that the graph already links to the company, it writes:

- an SEC EDGAR **claim** — `filing_type` "DEF 14A" (its own filing family, so it sits
  beside the pair's 13D/G or Form 4 claim instead of overwriting it),
  `voting_power_pct`, `read_from` "table", the filing as `source_url`, its date as
  `source_date`;
- the figure on the pair's active OWNS edge.

What it does not do:

- It draws no new edge (the table names people, not the stake's evidence).
- It writes nothing for "below 1 %".
- It never renames a node.

Why: until 2026-11-03 it set "Brin Sergey" to "Sergey Brin" with no claim or history,
and wrote the figure with no claim at all.

The company is found by `entity_id` or the shared resolver, and its stored CIK goes to
the reader. The old name lookup asked for `(c:Company)`, a type that does not exist.

### Finding the company and its filing

The company is resolved like every SEC scrape: the CIK the caller holds, else
`search_company`; then the newest `DEF 14A` in the submissions file.

Why: the old browse-edgar name search matched the start of the registered name, so
"Amazon.com" never found AMAZON COM INC (findings item 47).

### The table is read as a grid

Findings item 47.

Each `<table>` is expanded into columns — colspan and rowspan. The rows above the first
owner row name the columns, and every figure is read from under its header:

- the **total voting power** column ("Total Voting Power", "Percentage of Aggregate
  Voting Power"; a total beats a per-class voting column) — also where the heading does
  not say "power": "Total Voting %" (Okta), "Voting %" (Carvana), "Percent (%) of Votes"
  (Expedia), "% of Total Vote" (QuantumScape), "Percentage of Total Votes" (First
  Citizens), findings item 384; or
- the percent of the **one class that votes**, where the heading calls every other class
  non-voting (`_only_voting_class`, findings item 378): News Corp's and Fox's "Voting
  Class B Common Stock" beside "Non-Voting Class A", Prelude's "Voting Common Stock"; not
  where a second class, or a preferred, has no such word; or
- the **percent of class** column, but only when the company has **one** voting class.

A filing that names a second class anywhere ("Class B common stock", "Class B Stock") is
multi-class, and its percent of class is not a share of the votes: Vanguard's 11.68 % of
Ford's common stock is not 11.68 % of Ford's votes, the Class B stock carries 40 %. A
multi-class filing without a voting column (Ford, Nike, Comcast in 2026) states nobody's
voting power, and the reader returns none, with a note.

#### What is an owner row, and what is not

- `*` is the proxies' "less than 1 %": the owner gets `below_one_percent: true` and no
  number.
- Section headings ("Executive Officers and Directors", "5% Shareholders") and the group
  total ("All executive officers and directors as a group") are not owners.
- Nor are the lines a table prints under one holder's own row — "Shares subject to
  voting proxy" and "Total" under the founder at Figma and Reddit (another holder's
  shares, named in its own row, and the sum of the two; findings item 168).
- A person's second row (Berkshire's Class B line, no name) continues the person above.
- Footnote marks, superscripts and a street address after the name (Amazon, Microsoft)
  are dropped.
- An owner listed twice (Tesla's Musk, as a 5 % holder and as an officer) is kept once.

A table whose heading names no names column, or says no word of ownership, is read by its
rows, as the table pass reads it (`_voting_of_rows`, findings item 384): Ralph Lauren's
85.5 % of his company's votes. An owner below 1 % is left out there.

#### Why a grid

The old reader guessed by position and read `*` as 0.4:

- Pichai, Porat, Hennessy and Shriram got 0.4 % of Alphabet's votes;
- Robin L. Washington, who holds no shares, got 92.2 % — the Class B column of the group
  row below her;
- it took a defined-terms table at Nike and a director's biography at Comcast for the
  ownership table.

The tests read the real 2026 tables of all ten issuers
(`tests/scraper/fixtures/def14a_*_2026.html`).

---

## The table's 5 % holders — owners no statement names (findings item 86)

A controlling holder that files no Schedule 13D/G is invisible to the 13D/G reader.

The case — Skydance's graph showed David Ellison as founder and CEO and **nobody owning
the company**. EDGAR holds no statement under the issuer, and the only public record is
the ownership table of its 10-K/A (2026-04-24, Part III Item 12): Harbor Lights
Entertainment, Inc. with 31,500,087 Class A shares = 100 %.

The issuer's own SEC scrape now writes the table's 5 % holders where no statement speaks
for the pair (`table_pass.write_table_holders`, called by
`read_table_and_close(..., write=True)` beside the absence rule — [*When the issuer's own table no longer names the
holder*](13dg.md#when-the-issuers-own-table-no-longer-names-the-holder) — the same
filing, one request).

### Where it runs

- In the issuer's own scrape.
- Over the whole graph in `manage.py close-absent-from-table` (rebuild step 7), which
  writes as well as closes since findings item 113.
  Its statement reading — the 13D/G filed since each table and the newest older one of
  each holder it names — runs as a step of its own, `manage.py write-table-statements`,
  BEFORE the securities bridge (findings item 249): the bridge links an issuer to its LEI
  through the cover CUSIPs of the statements about it, and while the table pass was one
  step after the bridge, 3,300 statement holders were written that the bridge never saw —
  a dry run on the rebuilt graph of 2026-12-16 still found 20 issuers to attach (Lam
  Research, Annaly, Lamar Advertising, Chesapeake Energy, Priceline …). The table pass
  takes over that reading (which table, who reported no position since) from an
  `ImportState` record and opens no statement twice; an issuer whose index of filers did
  not answer in the first step is read again in the second. A company that has no table gets
  the statements that speak for today ([*A company without a table*](#a-company-without-a-table)).

Why the whole-graph pass is needed: a holder is found among the nodes the graph holds,
so the issuer's own scrape depends on what was scraped before it. Security Benefit Life
Insurance Company holds 100 % of Franklin BSP Realty's Series H, and in the rebuild of
2026-11-12 its node (EDGAR spells it "… Co /Ks/", found by the name key) was written 21
minutes after Franklin BSP's scrape, which found nobody — a guard on the populated dev
database had counted the edge.

The pass over the finished graph does not depend on the order. It reads the table of
every company a 13D/G or table holding points at, not only the scrape targets
(user, 2026-11-13): a company known only as some holder's 13D/G issuer has few
statements in the graph, and its table names the rest. For a company that is gone it is
the last one of its time ([*The last table of a company that is
gone*](13dg.md#the-last-table-of-a-company-that-is-gone)).

A holding that has ended points at its company like an open one (`_table_issuers`, findings
item 483). Until 2026-12-31 only the open ones did, and Comcast showed Microsoft until 2008
and nobody since, Klaviyo and Chewy the Lone Pine Capital of years ago: 48 companies whose
own table of that year named their holders, and 45 that are gone. A company is not asked
again once the end of its shares has ended its holdings and none is left open.

Measured on dev (2026-11-13, read-only): 956 companies, 654 with a table, about 1,100
holdings written (BlackRock about 310, Vanguard about 180), about 450 rows covered by a
statement, 660 not resolved; about 260 holders are new nodes, each an exact EDGAR
registrant written by its CIK.

### What is read

`proxy_statement.read_holder_table` reads every row with a percent, each percent column
under its header.

#### The stake is the largest stated class percent, with its class

The class (`share_class` "Class A") comes from the column's own header, a spanning
header above it, or the shares column left of it as Molson Coors' "Class A Shares |
Percent of class".

What names no class (item 113):

- "Class of Securities";
- the footnote mark of "Percent of Class 1";
- a numbered class, unless its security comes after it ("Class 1 Common Stock").

#### A preferred class beside common stock is not the stake

Item 116.

The common percent is beneficial ownership and already counts the shares the preferred
converts into.

- QXO's Jacobs Private Equity II, 35.7 % of the common and 90.0 % of the Convertible
  Preferred, holds 35.7 %. The 90, stored without a class, summed with Vanguard's 7.8 to
  102.3 %.
- A row that states a preferred only keeps it (Security Benefit Life, 100 % of Franklin
  BSP's Series H), and its class says what it is: "Series H Preferred Stock". Cut to
  "Series H" it read as a class of the company's shares, and the 100 % stood among the
  votes (findings item 398).

#### A total over every class is a security of its own

It is not the preferred left of it:

| Issuer | The column | The row | Read as |
|---|---|---|---|
| Victory Capital | "% of Total Capital Stock" | Amundi: 4.9 % of the common, 27.8 % of the capital stock | 27.8, "Capital Stock" |
| Arbor Realty | "Total Shares of Voting Stock" | Arbor Commercial Mortgage: 1.3 % of the common, 64.8 % of the Special Voting Preferred, 6.2 % of the voting stock | 6.2 |

#### A column per security names every row's class

In a table with a **column per security** every row's class is named, by its kind where
the header gives no letter ("Common Stock", "Convertible Preferred Stock"). So the panel
never adds a preferred-only holder to the holders of an unnamed class (LENSAR: 100 % of
the Series A beside 8.4 and 5.1 % of the common).

A one-class table names none, as the 13D/G holders of the same class carry none.

**Voting and non-voting common stock are two securities** (findings item 384): Prelude
Therapeutics' table has a column of each, and Baker Bros. holds 15.8 % of the one and
48.7 % of the other. The stake is 48.7 % of the "Non-Voting Common Stock", not 48.7 %.

#### What a percent column is a percent OF

Findings item 117.

- A column that names no security takes that of the shares column left of it (Molson
  Coors' "Class A Shares | Percent of class") — but only inside its own group: a percent
  under a heading that spans it is a percent of what that heading names.
- Units of the operating company under an Up-C or an UPREIT ("LLC Units", "Partnership
  Exchangeable Units", "OP Units") are a security of their own.
- A heading the reader has no word for, beside a group it has one for, is another
  security named by its heading (Penguin Solutions' "Issued CPS").
- Like a preferred, neither is the stake of a row that also states a percent of the
  stock, and either is kept, with its name, when it is all the row states.
- A column of every class together, right of the classes — "Class A | Class B | Total
  Voting % | Total Ownership %" (Okta, ThredUp) — is of no class, and of two equal
  figures the one of a class is the stake (findings item 384).

Why — read with the class of the group to the left:

- Malibu Boats' own 98.6 % of the LLC was 98.6 % of its Class A;
- SK Telecom's 100 % of Penguin's convertible preferred was 100 % of the common;
- 3G's 90.7 % of Restaurant Brands' exchangeable units was 90.7 % of the common shares;
- BlackRock's 7.1 % of ThredUp's Class A, also 7.1 % of all shares, was 7.1 % of Class B.

**One percent heading over a column per class** (findings item 384): News Corp's "Percent
of Class" spans "Non-Voting Class A Common Stock | Voting Class B Common Stock", Comcast's,
Dick's and Zillow's a class each. The columns under it are read, each with its class
(`_a_column_per_class`). As one column the figures of a row were joined ("0.03 100") and
stated nothing: Brian L. Roberts' 100 % of Comcast's Class B, Edward W. Stack's 58 % of
Dick's.

#### A class named per row

A "Title of Class" column names the class of each row instead. Its cell stands beside
the figures (Liberty Global, Lennar, Forward Air) or alone on a row above a group of
holders (Universal Display: "Common Stock", then "Series A Nonconvertible Preferred
Stock").

- The class in force goes in front of the percent column's header, so the row is read as
  a table with a column per class is.
- Where a holder takes a row per class, the name cell goes on below the name with "c/o
  …", an address or a title. A row that brings a class the holder has no figure for yet
  continues that holder when it has no name, starts with "c/o" or a title, ends in "&"
  or a comma, or follows a row that already continued it.
- A NAME beside a new class is a new holder (Lennar: GAMCO on Class B right above
  Vanguard on Class A).
- A "Title of Class" heading that spans the percent columns is a heading over a column
  per class, not a class column (Universal Health Services, LENSAR).
- Liberty Media and its sister companies name the classes by their trading symbols, under
  "Title of Series". The proxy's first page says what each stands for: "Series A Liberty
  Formula One common stock, par value $0.01 per share (FWONA)". The table is read as if it
  said that itself (`_by_class`). Before, the 8.8 % of Linonia Partnership, of Liberty
  Media's Series A, read as 8.8 % of the company.

Why: before, Liberty Global read as "c/o Liberty Global Ltd." 67.8 %, "Clarendon House"
13.6 % and "Chairman, Chief Executive Officer &" 22.2 %; now John C. Malone holds 67.8 %
of Class B.

#### A percent that is no stake

- A nominee table states the votes each director got last year ("2025 AGM Votes in Favor
  (%)", NovaGold: every director at 85–99 %).
- A section heading states a threshold ("More than 5% owners:", "Greater than Five
  Percent Holders").
- A table of the company's own rule about holding shares states how far each director
  meets it: Sensata's "% Shareholding Guideline Achieved", ARRIS's "% of Share Holding
  Requirement Met", Access National's "Ownership" over "Value vs. Requirement" (findings
  item 384).
- None of them is a percent column.
- A section heading that stands in the class column, alone on its row ("Directors and
  Executive Officers"), is no class either.

Only the stated FIGURE is set aside, though, not every header that states one:
"Percentage (* Less than 1%)" is the commonest note on a percent column.

Why (findings item 142, 2026-11-22): while any header with a figure was refused,
Whirlpool's director table read no row and no record date. The statements pass
(`write_statements_since`) began at the filing day (2026-03-10) instead of the record
date (2026-02-09), and the 13D Appaloosa filed on 2026-03-03 — with its voting group of
five — was not read.

#### Where the header does not say it, the cells do

Findings items 139, 143, 144, 150; `_percent_columns`, `_first_data_row`,
`_is_address_line`. Layouts the header alone did not explain:

**A voting-power column headed without "percent" or "%"** — Liberty Global's "Voting
Power" (John C. Malone 30.3 %), Restaurant Brands' and Penguin Solutions' "Total Voting
Power". It is a percent column when its figures carry the sign, in their own cell or the
cell right of it ("30.3 | %"); a column of vote counts is not.

**A row that opens with a date** — Whirlpool's 5 % holders table ("Schedule 13G Filed On
| Name and Address of Beneficial Owner | …"). The first data row is found by the row's
first cell that is no value, not by its first cell.

**No header cell over the percent** — OneSpan's header is "Name and Address of
Beneficial Owner | Amount and Nature of Beneficial Ownership" over "3,720,220 | (2) |
10.0%". When the header names no percent column at all, one column of "n %" cells under
no header cell, stated on two rows at least, is the percent of the class. Two such
columns are not guessed.

**No header cell that says "Name", or none of the ownership words** — Franklin Covey's
table is headed "As of November 30, 2026 | Number of Common Shares | Percentage of
Class": no "Name", no "Beneficial Owner", and none of the words the reader knew an
ownership table by (`_name_columns`, `_says_ownership`).

- A share-count column beside a percent column that says of what ("Percentage of Class",
  "% of Common Stock", "Percent of Outstanding Shares") says ownership as "beneficially
  owned" does: The New York Times' "Name and Address | Shares of Class A Stock | Percent
  of Class A Stock". The count is needed — a fund's "Name of Board Member | Companies |
  Value of Securities | Percent of Class" lists what a trustee holds of OTHER companies
  (Nuveen, Ellsworth).
- Where no cell says "Name", the first column holds the names when it is headed by
  nothing (Humana, Macy's, Celanese) or by the table's day alone (Franklin Covey) — and
  the percent names the class ("of Class", "of Common Stock") or the header says
  "beneficially"/"owned" (Activision). "Shares | Weighted Average Exercise Price |
  Percentage of Shares Outstanding" is the overhang table of an equity-plan proposal
  (Hain Celestial, Simulations Plus: rows "Outstanding stock options", "Shares available
  for awards"). A first column headed by anything else ("Fiscal Year") is not guessed.
- A table of its own for the preferred holders names its security though it is one class
  (Tortoise Energy: Prudential's 82.9 % is of the preferred shares), and the names column
  may be the one to say which — Kayne Anderson's "Name of Owner of Preferred Stock".

Why (findings item 334, 2026-12-22): Franklin Covey's table was read as no table in the
proxies of 2025 and of 2026. No row stood uncovered, so the statements pass read only
the filers of the 410 days before the table — and BlackRock, 8.7 % in the table, whose
newest 13G/A was of April 2025, left the graph when the 2026 proxy became the newest.
Of 944 newest proxies on dev 17 read differently with the rule, among them 14 that had
given no row at all.

**A heading that does not say what the table is** (findings item 384; `_heading`,
`_lists_holders`, `_names_by_position`). Nothing stands over the names at Ralph Lauren,
Roku, Okta and First Solar; a section line does at Cloudflare ("Named Executive Officers
and Directors:"); NOV writes "5% Owners", Citizens Financial "Name | Total | %", Hurco
"Name and Address" and nothing over the figures; Roper's table has no heading at all.
What a table HOLDS says it then. It lists the company's holders when it has share counts
beside a percent, and one of:

| Sign | For example |
|---|---|
| "beneficial", the votes, or "Name and Address" in the heading | Roku, Ralph Lauren, Hurco |
| a line only such a table has | "5% Stockholders:", "Principal Stockholders" |
| the row it ends with | "All directors and executive officers as a group" |
| two of the large asset managers by name | Citizens Financial, Columbia Banking, Roper |

- "Owned" alone is no sign: "Shares Owned | Percent Vested" is a plan's table.
- The names stand where most rows begin, past a column that names the security
  (interclick: "Common Stock | Gerald Unterman …"), up to the first figure.
- One line over a group of holders is no heading of a column, unless it names a class
  (EchoStar's "Class A Common Stock:").
- Also read: a heading in small capitals ("N AME AND A DDRESS", Wendy's), one spaced with
  a dozen empty rows (Hut 8), "% (1)" in it, whose mark is no figure (TWFG), a percent in
  the count's cell ("538,694 (55.9%)", Graham Holdings), "11.6 | %" under no heading.

Why (2026-12-25): of the 724 proxies filed in the year and a half before, 80 gave no row,
though most state a holder of 5 % or more. With the rules 66 of the 80 are read, no row of
the proxies read before is lost, and 31 of these say more. Of the other 14, eight are
funds, four name no such holder (Digital Ally: "5% or Greater Stockholders: None"), and two
print the table as text, without a table's markup: Expand Energy and Lesaka.

A proxy read by half did more harm than one not read. Dick's and Cardinal Infrastructure
print a table of the investors and one of the directors, and only the first was read. So
the proxy "no longer named" Edward W. Stack (45.94 % of Dick's votes) and Cardinal's three
founders (45, 29 and 29 %), and the table pass ended their holdings.

`write-table-statements` says at its end which companies' tables name no holder of 5 % or
more: a new layout shows there, not a year later as a holder that is gone.

**The holder named above its address row** — "BlackRock, Inc." alone on a row, the
figures on "50 Hudson Yards | 6,085,591 | 13.87%" below.

- The name row has no figure and was dropped; Dime Community's five holders were all
  written under their street, others under "Malvern, PA 19355" or "Hamilton, Bermuda
  HM11" (26 rows in nine of 663 cached proxies).
- A figure row whose name cell is a line of an address from its first word takes the
  name that stood alone above it: of several such lines the first with a legal form or a
  footnote mark ("State Street Corporation (3)" over "State Street Financial Center"),
  else the last (an unknown heading, then the name).
- A known heading or a line ending in ":" ends what stood above.
- A cell that begins with a name and goes on with the address is the holder's own row.
- A number in front of a name with a legal form ("59 North Capital Management, LP") is
  no street.

**A numbered table** — Ovintiv's "1 The Vanguard Group (1)", "2 BlackRock, Inc. (2)", "3
FMR LLC (3)" (findings item 151). The numbers are dropped only when the rows that begin
with one count 1, 2, 3 … in the table's order, two of them at least: a number alone does
not tell a row's from a name's ("65 Equity Partners", "3M Company").

**"c/o" is an address, not a group** (findings item 152) — "John C. Malone c/o Liberty
Media Corporation" is cut to the name like "… and affiliated entities" is, but the stake
stays the person's own.

- Why: it was flagged a group's, and a group's stake is written on a company only, so
  eight such holders of 663 tables (Malone at three issuers, Tilman J. Fertitta at Wynn,
  Peter R. Kellogg) were never written.
- Where the street is cut first, the "c/o" left alone at the end goes too ("Patrick W.
  Galley c/o").

#### The row's name ends where its address begins

Findings item 164.

A table's name cell often carries the holder's address. It is cut from the first number
of a run, and from "P.O. Box", whose number follows the words (`_ADDRESS_RE`).

Why: "717 5 th Avenue", the ordinal's "th" set apart by a superscript, was cut at " 5
th" and left "Slate Path Capital LP 717". A name with such a tail matched no statement
filer and no EDGAR registrant, so the row was not written at all: 11 of the 723 tables
read on dev (2026-11-28) had one.

A number can be the name's own (`_before_street`, findings item 387): "Fund 1
Investments, LLC", "MA 1994 B Shares, L.P.", "New Enterprise Associates 13, L.P.". It
stays where a legal form follows it within three words, none of them a street's, and what
stands before it is neither a company with a legal form already nor a person ("Warren E.
Buffett 2 Berkshire Hathaway Inc." is a footnote's number and the next holder).

#### A footnote's mark is no part of the name

Findings items 387 and 425. `holder_names` cuts a name cell at its marks (`_MARK`):

| Mark | Example |
|---|---|
| one small letter in brackets | "Harris Associates L.P. (e)" |
| a number, also set apart by its tags, in round or square brackets | "Bares Capital Management, Inc. (1 3 )", "H&F Investors[1]" |
| a sign, bare or in brackets | "Prudential Financial Inc. (*)", "Dyal Capital SLP LP†", "Jack Markell^" |
| "as defined …" in brackets | "GAMCO Investors, Inc. (as defined below)" |

What stays is the name's: capitals in brackets ("General Atlantic (CH), L.P.", "INR (II)
Investments, LLC"), "UMH 401(k) Plan", a sign inside a word ("E*TRADE"), a plus with words
behind it ("Canal+ SA").

- **What stands behind a mark is another holder or an address.** It is taken as a second
  name only with a legal form: "First Trust Portfolios L.P. (a) First Trust Advisors L.P.
  (a) The Charger Corporation (a) 120 East Liberty Drive" gives three names, "Orbis
  Investments (5) Orbis House, 25 Front Street" one.
- The legal form behind a mark belongs to the name before it ("The Vanguard Group (1),
  Inc.").
- "and affiliates" goes from these names as from both sides of a comparison
  (`names.without_affiliates`, `13dg.md`).
- **The row's own `name` keeps the mark.** The answers of the footnote reader in the bucket
  call a row by it; only `names`, what a holder is looked up by, are cut.

Why: until 2026-12-29 only plain numbers in brackets were cut, and a name with a letter or a
sign was found nowhere. Most of those holders have a 13D/G of their own and were in the graph
through it. Nine were missing, among them Harris Associates with 7.78 % of Ally and the
Larson family's trust with 10.7 % of Rockwell Medical, and three holders of News Corp did not
carry the votes its table states. It came out when a model read 100 of these tables beside
the reader. Of 14,733 name cells in 915 proxies, 281 gave other names after the change.

#### What goes on the edge

- A voting-power column is `voting_power_pct`, and so is the percent of the only class
  that votes. A holder with a 13D/G of its own gets it beside the statement's stake, a 13D
  filing group from the row of the party that speaks for it (`13dg.md`, *What a group
  votes*).
- What the table says of all its holders goes on the company: `votes_by_class`, where a
  percentage of a class is no share of the votes (`13dg.md`, *When a percentage is no share
  of the votes*).
- The table's **day** (next section) is the start, as a lower bound (`since_basis`
  first_reported) and `event_date`.
- The edge carries `filing_type` "DEF 14A", "DEFC14A" (a contested election's proxy) or
  "10-K/A", `read_from` table, the filing as `source_url`.

A data row's figure has a digit. Why: Skydance's header row ("Name of Beneficial Owner |
Shares | % | Shares | %") was once taken for the first data row — "%" looked like a
figure — so the table read as none.

#### The day the table speaks for

Findings item 462, `table_day.table_as_of`. It dates the holdings the table names, and the
statements "filed since the table" are counted from it: too late a day, and one filed in
between is judged by a table that could not know it.

The heading's own day comes first ("Shares Beneficially Owned as of April 2, 2026"). Else
the text in front of the table is read by paragraph and sentence. Of the sentences that
state a day the best kind counts, and of that kind the nearest:

1. one that speaks of the table and its holders ("The following table sets forth, as of
   March 19, 2026, … beneficially owned"), or says what day the figures are of ("amounts
   and percentages are as of March 16, 2026");
2. one that counts the shares ("based on 157,991,593 shares … outstanding as of …");
3. one that counts the 60 days within which a right to shares is as good as a share;
4. one that speaks of a beneficial owner.

- **A day needs the words in front of it.** "As of" dates what the sentence states. "On"
  and "at" date events as well ("our Offering, which closed on April 16"), so a holding, a
  share count or somebody's knowledge of one has to stand before them ("known to us at").
- **Of two days in one sentence the first:** "the ownership as of December 31, 2025 of the
  only persons known by us as of February 20, 2026" (Whirlpool).
- **A day after the filing's is not the table's.** Carnival's table of January 13 counts the
  shares its directors can acquire until March 14, and was filed on February 27.
- **Not the table's either:** one officer's own day ("as of October 29, 2025, the date on
  which she stopped serving", Baxter), what a plan has left, a unit's exchange ratio.
- **"As of the Record Date"** is what one proxy in ten says. The day is the first the
  document states as such: the notice of the meeting opens it.
- A table without a day takes the next ownership table's. Where none has one, none is
  stored.

Why: until 2026-12-29 the first "as of" of the 40 pieces of text before the table was the
day. Ivanhoe Electric's was a stockholders' agreement of 2021, Goodyear's the end of an
audit in ten months. Of 723 proxies 121 get another day by this rule and 106 one where they
had none; one loses a day that was the end of a fiscal year. It came out, as the footnotes'
marks did, when a model read 100 of these tables: of the 67 days it stated 66 are ours now,
and in the last the model is wrong.

### Which rows are written

The holder must be named strictly, since proxies name loosely ("MUFG", "Vanguard",
"GAMCO Investors, Inc. One Corporate Center Rye, NY"). The address, footnote marks and
"Entities affiliated with" are cut, "A/B" is two names ("Warren E. Buffett/Berkshire
Hathaway Inc."), and so is one that starts over behind its legal form ("State Street
Corporation State Street Global Advisors Trust Company", 8.3 % of Southwest Airlines and
nobody's name as a whole: `_names_in_a_row`, findings item 466). Then the row is written on
the first match below.

An address is cut from its first digit, and (`_without_address`, findings item 338) where it
begins with none:

- a house number written as a word, up to a place word or a ZIP code: "MetLife Investment
  Management, LLC One MetLife Way Whippany, NJ 07981", "KLR, LLC Two Alhambra Plaza Suite";
- a building's name behind the LAST legal form of the text: "State Street Corporation State
  Street Financial Center" (six issuers), "Dimensional Fund Advisors LP Palisades West, Building
  One". A text that goes on with a second holder is not cut for a building ("State Street
  Corporation State Street Global Advisors Trust Company"), and "Trust Company of the West" is one name.

The words in front of a group's name are cut in every wording 944 proxies use (findings item
347): "Entities associated with RTW Investments, LP" as well as "… affiliated with", "Entities
and individuals affiliated with", "Investment funds affiliated with", "Funds advised by",
"Investment Funds managed by". They are cut before the address, or a name that begins with a
number is taken for a street: "Entities affiliated with 683 Capital Management LLC" named
nobody, and the 13G it confirms (8.18 % of Mereo BioPharma) was ended as no longer in the
table. And a line with the postal code in front ("5230 Paradis, Norway", Transocean) is an
address, by the country's name at its end. Replayed on the 944 proxies: 22 rows in 11 tables
change, 933 tables read as before.

In 944 proxies 32 rows of 5 % or more, in 30 of them, kept such an address: names no node and no
registrant matches. Not cut: a place inside a name without a legal form, and a name set in capitals only
("BANK OF NEW YORK MELLON ONE WALL STREET", registered funds, whose tables are not written).

The row is written on:

1. one Entity of exactly that name or name key, else
2. for a name with no legal form, one Person of exactly that name whom the graph ties to the
   issuer — a seat, a holding, a filing group's member; never a namesake from elsewhere
   ([deduplication.md](../deduplication.md#one-rule-two-doors), findings item 276) — or, with
   nobody of the kind, who files beside the issuer on another company: Eric Lefkofsky, 100 %
   of Tempus AI's Class B and 57.9 % of its votes, is a party of the issuer's own 13D on
   Personalis and stood in the graph for nothing else (findings item 367) — else
3. an EDGAR registrant of exactly that name (`_browse_index` + `_exact_registrant`):
   the node of its CIK, or a new one.

A new company is written **with its holding, not before** (findings item 369). A row may
still be left out once its holder is known: a statement names the holder on its cover, the
holder has reported since that it holds nothing, or EDGAR's index did not answer. Until
2026-12-30 the company was written first and stayed: "MA 1994 B Shares, L.P.", a row of
Carnival plc's table that a 13D of its family names, and twenty more stood in the search of
dev with nothing to them.

A node of step 1 that somebody wrote by its name alone (a nameless id, no CIK, no LEI — a
13D group's member whose cover gives no CIK, an Exhibit 21 row) and whose name has a legal
form is asked at EDGAR under its own name, as step 3 asks, and takes the CIK of the
registrant of exactly that name. Why: which node a row lands on must not depend on what
was written before the table was read. Leonard Green & Partners, L.P. on Clarivate stood
on `sec:0001175523` while Clarivate's table was read before Life Time's 13D, whose group
names it, and on a name-only node once every statement was written first (findings item
275). Asked by the node's name, not the row's: "Entities Affiliated with KKR" finds KKR &
Co. Inc. by its name key.

- A person is never minted from a proxy's spelling.
- A group row ("Entities affiliated with X") is written only as the company X, never as
  the person — the stake is the group's.
- Two nodes of the name → none (no guess).

Why: the fuzzy resolver the measurement first used put MUFG's 24 % of Morgan Stanley on
"Morgan Stanley MUFG Securities Co., Ltd.".

#### Over a statement that speaks for today no more

`_overtaken`, findings item 481.

A 13D/G answers for its holder's row: it is the holder's own word, with the count behind it.
Until 2027-01-01 it did so however old it was. The row was not written, and the finishing step
then dimmed the statement for its age. CNH's page showed Exor with 26.9 %, a figure of 2016,
greyed out and not counted, where CNH's own table of 2026 says 29.6 %. On dev that was so of 92
rows at 70 companies.

The row is written where the statement was filed before the day the table speaks as of, and

- [its form's window](13dg.md#how-long-a-statement-speaks) has passed, or
- it is the holder's last report ("5 percent or less") on **another class** than the row. Todd
  McKinnon's, of 2024, is on Okta's Class A; the table of 2026 gives them 84.7 % of Class B. It is
  another class where the two name different letters, or where the statement says "Common
  Stock" and the table knows one without a letter beside the lettered row.

A last report on the same class answers for the row, however old it is: the table then quotes
an earlier statement. FMR had reported 4.5 % of Bancorp three weeks before the proxy of May 2026
gave it 11.3 %. And the table has to speak for today itself: that of a company that is gone
([its last one](13dg.md#the-last-table-of-a-company-that-is-gone)) overtakes nobody.

What is written, and what stays:

- The row stands on the pair's own holding, in the statement's place: its percentage, its class
  and its day, the older of the two beginnings. The statement stays as the holder's claim, and the
  [stake history](../data-model.md#a-step-from-a-statement-to-the-companys-table) has the step from
  one to the other.
- The holder of the statement is the holder of the row, as it was while the one covered the other
  (`_the_one_of_before`): "Chris Comparato" in Toast's table is the Christopher P. Comparato who
  reported. A party to a filing group is asked for too.
- Rows of several signers of one overtaken joint report are of the same shares as a rule, each
  printed with its own number. The largest is written (`_inside_another`): George M. Marcus 39.4 %
  of Marcus & Millichap, and not the 37.1 of the company that holds most of them for Marcus.
- Whoever reads the old statement again, the holder's own scrape or the issuer's, writes its claim
  and leaves the row (`sec_writer._behind_the_table`). A statement filed after the table's day takes
  the holding back, and so does a last report nobody had read yet.

### Which rows are not written

#### A row under 5 %

The directors' "*" rows.

#### A registered fund's table

`is_registered_fund`: it files N-CSR, NPORT-P or 485BPOS. Europacific Growth Fund's
proxy lists who holds each share class of record: IRAs, pension plans, "Individual
Investor".

#### A block several rows share

`_shared_blocks`: the same percent of the same class on several rows adding up to more
than 100 %.

- Skydance lists Harbor Lights and David Ellison (deemed, as its controller) both at
  100 % of Class A — written once, on the one company.
- Molson Coors lists four rows at 96.2 % of Class A (the Coors and Pentland sides of the
  voting trust) — written on none; the table does not say which holds it (the item-111
  rule: one block, one owner).

#### A part of another security than the company's shares

`_is_part_of`.

A row says how many shares it is and what percentage, and so of how many. Where that is far
more than the company has, the row speaks of something else. AllianceBernstein Holding L.P. has
92,284,367 units on the exchange and about a third of the partnership that does the business,
and its annual report prints who holds the units of that one: Equitable Holdings with
202,370,757, "68.3 %".

- The company's own count is the last one before the table's day or the first after it, the
  larger of the two (`sec_shares.SharesOverTime`): a table is set in the new shares where a split
  lies between them (Booking's of April 2026, where one share became 25). Up to twice that passes
  (`company_share.DRIFT`).
- Of several counts in a row the smallest decides. RealLoys prints Gust Kepler's preferred
  shares beside the common ones, and by the larger number the right 13.9 % would be refused.
- A row that names a lettered class is not asked, for its base is one class. Nor is one a model
  has read, which brings no count.
- A company that states no count refuses nobody. One whose count was lost to the network has the
  row left out and its table read again, as [a lost name search](#a-holder-nobody-looked-up-is-not-a-holder-edgar-does-not-know) has.

Of 485 rows of 5 % or more with a count and without a class, at 172 companies of a copy of dev,
it refuses this one.

#### A pair a 13D/G statement speaks for

One open that [the table has not overtaken](#over-a-statement-that-speaks-for-today-no-more), or
one that ended on or after the table's date.

- Berkshire's 13G/A on Pool closed 2026-03-31, after the table's 2026-03-26 filing, and
  the table must not reopen it.
- A statement that ended before the table says nothing about it (Vanguard on Sirius XM).

#### A holder those statements name otherwise

Their holders' names, aliases and controlling parents, and the open statements'
reporting persons (`covers_row`, findings item 214).

The names agree in the word that says who the holder is — a company's leading word, a
person's surname. A name without such a word ("Capital International Investors") agrees as a
whole or not at all (`_same_holder`, findings item 467).

- Not the one shared word that keeps a statement open, `named_in_table`: by it 26 rows
  on dev were left out for a word like "acquisition", "asset" or "insurance" — "ML
  Acquisition Company, LLC", 82.6 % of Camping World's Class B, for Crestview's
  reporting person "CVRV Acquisition LLC".
- Nor the whole name: that would write "Vanguard Group" beside the Vanguard units that
  file in its place at 180 companies.

The pass that looks a row up in EDGAR's index first (`write_older_statements`) judges by
the same rule (`_answered`).

A name the holder took only after its statement answers as a whole or not at all: Barclays
Global Investors' 13G/A of 2007 stood for Apple's row "BlackRock, Inc.", because its filer is
BlackRock Institutional Trust Company since BlackRock bought it
([13dg.md](13dg.md#a-name-the-holder-took-later), findings item 479).

One statement covers less than its names say: the one its filer made under the name its
parent bears today. "BlackRock, Inc." in a proxy of 2026 is the new BlackRock, not the
company that signed so in January 2024 ([the parent's word](13dg.md#where-the-parent-never-filed-the-issuers-table-is-its-word),
findings item 469). Such a row is counted `taken_over`.

#### A holder that left after the table

Findings item 116.

The reporting persons of a 13D/G statement filed since the table that reports no
position (`exited`, from `write_statements_since`, see *The statements filed since the
table*).

- MiniMed's proxy of 2026-08-21 names Medtronic with 89.86 %; the split-off closed on
  2026-10-15 and Medtronic's 13G/A of 2026-10-16 states 0 % — unread, so the row was
  written beside FMR's 13.5 % and Capital Ventures' 7.8 %, 111 % together.
- Matched by the whole name (`_same_holder`), not by one shared word: Vanguard Capital
  Management is another filer than The Vanguard Group, whose exit it follows.

#### A holder whose newest statement is an exit

Findings item 159.

What the code does:

- The reporting persons of the exits read — by `write_older_statements`, and by the
  issuer's own scrape (`ownership_exits`, with their filing dates) — are not written
  from the table, as those of the statements since are not (item 116).
- An exit counts for a year and some weeks before the table (`EXIT_WEIGHT_DAYS`, 410). A
  5 % holder amends within 45 days of each year's end, so an older exit is not its last
  word — Anson Funds' exit of 2021 is the newest statement EDGAR's index lists on Genius
  Brands, whose proxy of 2026 quotes Anson's 13G of 2026-02-17.
- A holder with an open statement is covered before any of this is asked.

Why: a proxy's 5 % row quotes the holder's own statement. The Vanguard Group's 13G/As of
2026-03-26 and -27 report 0 % — its holdings went to Vanguard Capital Management and
Vanguard Portfolio Management — yet Lexeo's proxy of 2026-04-15 still lists it at 5 %
"based on … a Schedule 13G filed … on January 30, 2026", Dave's quotes one of July 2025,
QuantumScape's one of February 2024.

- The exit was filed before the table, so the statements since never read it, and
  `write_older_statements` read it and dropped it: 17 tables in the rebuild of
  2026-11-26b wrote Vanguard from the proxy.
- The issuer's own scrape did the same (Sirius XM: its scrape closed Vanguard's 13G/A at
  the exit, then the DEF 14A wrote "VANGUARD GROUP INC 5.4 %").

The other table-written holders the rebuild left (about 145 of 168) filed no statement
on that issuer at all, by EDGAR's index: Vanguard Capital Management and Vanguard
Portfolio Management (new in 2026), BlackRock, Inc. under its new CIK 2012383, State
Street, Dimensional — the table is all there is.

### The statements the table pass reads first

#### The statements filed since the table

`write_statements_since`, findings item 116, the user's choice of 2026-11-14.

The graph holds the 13D/G statements of the companies it scraped. The whole-graph pass
(`close-absent-from-table`) reads the tables of companies nobody scraped — a node only
as some holder's 13G issuer.

What the code does:

- For each of them the pass first reads the statements filed after the table's record
  date and writes them exactly as the issuer's own scrape would
  (`fetch_ownership_filings` given those filings,
  `ownership_filings._write_ownership_filings`).
- The filings come from the submissions document the pass already holds — it lists the
  filings a company is the subject of beside its own — or, where its recent list does
  not reach back to the table (a bank's thousand newest filings span days), from the
  13D/G feed; one request per statement.
- An exit read this way closes nothing by itself (the older holding it ends was filed
  before the table and is not read): its persons are handed to the table writer, which
  leaves their rows out.
- Not for a registered fund. The issuer's own scrape, which has just read every
  statement, does not do it.

The case — Charter's proxy of 2026-03-12 lists Liberty Broadband (29.07 %) and The
Vanguard Group (7.26 %); since then both state 0 %, Vanguard Capital Management reports
7.31 % and Cox Enterprises 28.7 %.

Measured on dev (2026-11-14, read-only): 634 companies with a table (funds apart), 4,238
statements filed since, read in 25 minutes.

- 2,399 holders, 1,374 of them not in the graph before (Vanguard Capital Management 256,
  Vanguard Portfolio Management 148, State Street 83, BlackRock 78);
- 518 newer than the edge the graph held, 448 the same, 59 already ended;
- 546 reporting persons with no position (The Vanguard Group 276), which keep 167 table
  rows from being written.

#### A table holder's own statement comes first

Findings item 157.

For a company nobody scraped, the whole-graph pass used to know only the statements
filed *since* the table (item 116). But a holder's yearly 13G/A is due in February and
the proxy follows in March or April, so its newest statement is as a rule a few weeks
**older** than the table — and was never read.

Measured on dev (2026-11-26): of 525 holdings the pass had written "named in its DEF
14A, in no 13D/G" at 336 never-scraped companies, **501 were of a holder with a
statement of its own on that company** (BlackRock on Assurant: table 6.4 %, 13G/A 6.3 %;
Intel on Mobileye; Endeavor on TKO).

The table row is the weaker reading — no statement date, often no class, no co-filers —
and where a controller reports its vehicle's block the rows overlap. Newmark's table
lists Cantor Fitzgerald, L.P. (99.1 % of Class B) and CF Group Management (100 %), 199 %
of the class, while Cantor's 13D/A of 2025-10-06 names CF Group Management as its
co-filer.

What the code does: before the table's rows are written, `write_older_statements` asks
**who has filed a 13D/G about the issuer**.

- It is one request to EDGAR's full-text index (`_statement_filers`:
  `efts search-index?ciks=<issuer>&forms=SC 13D,SC 13G,SCHEDULE 13D,SCHEDULE 13G`), which
  lists each filing with every party's CIK and name. The 13D/G feed names no filer, and
  reading an issuer's whole feed costs about 80 requests.
- The index is read through `sec_client.search`, which takes an answer only when the
  index says it searched everything (findings item 320): its gateway sends its own error
  as HTTP 200 without any hits, and an answer can say `timed_out` or count missing
  shards. Such an answer, and an empty one to a request that had to be retried, is asked
  once more and then counts as a lost request — the index "did not answer", and the
  table pass asks again — where it used to read as "nobody filed" (Wealthfront, USA Rare
  Earth and Freshpet in the rebuild of 2026-12-20).
- Which filers have their newest statement read (`_older_entries`) — see
  [Which older statements are read](#which-older-statements-are-read) below. What is
  written is written as a scrape of the issuer would; a row is then covered, and a
  co-filer's row with it.
- Not asked by the issuer's own scrape, which has read its statements.
- A statement filed after the table stays `write_statements_since`'s, and one the graph
  holds (by the filer's CIK) is not read again, save
  [as its holder's own scrape read it](#one-its-holders-own-scrape-has-written). Nor is one of
  a party to a filing group the graph holds, see [below](#the-parties-of-a-filing-group-are-held-too).

##### Which older statements are read

Findings item 296.

Until 2026-12-18 a filer was read only when **the index's name for it** was a 5 % row of
the table. The index names ONE party of a joint filing, and a table names whom it
likes:

| Issuer | The index says | The table says |
|---|---|---|
| Dolby Laboratories | `Dolby Dagmar` (13D/A of 2026-02-13, ten reporting persons) | her trust 83.9 % of Class B, "David Dolby" 97.8 %; her own row 1.2 % |
| Dolby Laboratories | `FIRST TRUST PORTFOLIOS LP` (13G of 2026-10-27) | "First Trust Advisors", a co-reporting person |
| Republic Services | `CASCADE INVESTMENT, L.L.C.` | "William H. Gates III Cascade Investment, L.L.C." |
| Corebridge Financial | `NIPPON LIFE INSURANCE CO` | "Nippon" |

Nobody noticed while the statement was newer than the table: one filed *since* the table
is read with no name check. Dolby filed its next proxy on 2026-12-17; the family's 13D/A
was now *older* than the table, matched no row, and the rebuild of that night lost the
voting group, ten nodes and the company's controlling holder. On dev 169 open 13D
holdings of never-scraped companies stood only on "filed since the table" — 126 of the
191 voting groups.

What is read now, of the filers the graph holds no statement of:

1. **Every statement of the 410 days before the table** (`EXIT_WEIGHT_DAYS`, the span a
   yearly 13G/A and an exit are weighed by) — whatever the table calls its holder, as one
   filed since the table is. What the table does not name, `close_absent_from_table` ends
   as it ends any other statement: a holder of 5 % or more, filed 60 days before the
   table, named by none of its reporting persons.
2. **An older statement whose filer the index names as an uncovered row does** — the rule
   of item 157, unchanged.
3. **An older Schedule 13D while a row is uncovered**, ten per issuer at the most
   (`OLDER_13D_MAX`). A 13D is amended on a material change, not every year, so a family's
   may be years old and still its word. Its **cover** decides
   (`_older_statements_to_write`): it is written when one of its reporting persons is the
   holder of a row no statement covers (`_names_the_holder`) — and
   no newer statement of the call speaks for that row already. Ray Dolby's 13D/A of 2013
   answers the family's rows too; Dagmar Dolby's of 2026 holds them, so his is read and
   not written.

   A person's row is answered by the person: more than the surname in common, or a
   nickname. By the surname alone (`covers_row`) "Kevin T. Keane 2016 GRAT", a trust that
   held 16.0 % of Astronics' Class B stock ten years ago, stood in for Robert S. Keane
   (findings item 395). Of the 96 old 13Ds on dev that answer a row, one does it by a
   surname only.

An older 13G that names no row is not read: it was due again every February, and one
that was not filed again is no holder's word.

The index is now asked for every table (before: only when a row was uncovered).

##### One its holder's own scrape has written

`_as_its_holder_read_it`, findings item 480.

A holder's scrape reads the statement and nothing of the issuer, so the percentage stands as
filed. The issuer's side divides every statement by [the newest share total](13dg.md#older-holdings-are-restated-against-the-newest-total). At a company nobody scraped the two met:
Berkshire's 26.5 % of Kraft Heinz, as filed, beside the others' parts of today's shares, of
which Berkshire's are 27.5 %.

- Such a statement is read here once more and divided with the others. It is one whose address
  lies in its holder's folder at EDGAR, and that no newer total has been applied to.
- Not one that has ended or speaks for today no more: a last report says what its holder
  [reported](13dg.md#the-figure-of-a-statement-that-speaks-for-today-no-more).
- A joint 13D stays its filer's line, and is read as that scrape reads it
  (`sec_13dg._as_its_filer_has_it`): what the filer shares the power over with companies of its
  own is its stake. The issuer's side writes [the group](13dg.md#a-voting-group-or-a-joint-filing) for it, and has the
  figure as the votes of all. Without that Naspers' 43.2 % of Skillsoft, Occidental's 72.9 % of NET
  Power, Altria's 41.0 % of Cronos and Nestlé's 14.3 % of Seres stood without a percentage in the
  normal view, seen in a comparison of two whole runs. The filer's scrape has written the group
  where the report says more than that line.
- One that no newer total changes is read again at the next pass, one or two requests that are
  answered from the disk.

On a copy of dev 208 holdings stood as their holders had filed them, 92 of them at companies
with a table, and 38 of these changed with today's total. At the companies of the other 116
nobody is divided, and they agree among themselves.

##### The parties of a filing group are held too

Findings item 395, the user's option A of 2026-12-25; `_parties_held`.

A joint Schedule 13D stands in the graph on the group's node: "Voting group · 12 parties",
with no CIK. The pass asked the holders it has for their names and their CIKs, and such a
node has neither of its parties. So a party's row was open, and its last statement of its
own was fetched for it and written as current, beside the newer one of its group:

| Holder | Its own old statement | Its group's |
|---|---|---|
| Nelson Peltz, Wendy's | 26.02 %, 2011-12-02 | names him, 2026-10-28; the table: 16.2 % |
| Cantor Fitzgerald, L.P., Satellogic | 17.7 %, 2024-11-27 | 4.7 %, its last report, 2026-05-19 |
| Biglari Capital Corp., Biglari Holdings | 73.2 %, 2024-11-15 | 61.9 %, 2026-12-15 |

- The parties of the table's day count as holders with their names, so their rows are
  covered, and as filers with their CIKs: those in force (`MEMBER_OF` without `until`) and
  those that left on that day or later. Mid Penn Bancorp's table of March 2026 names General
  American Capital, LLC, a party until the group's amendment of May. Asked for the parties
  of today, the pass wrote its 9.6 % beside the group's 10.1 % of the same shares (findings
  item 383).
- A statement of a party's own that is NEWER than the group's is read: at StepStone, Thomas
  Keck's of December 2026 beside his group's of September 2025.
- A row that bears exactly a party's name is that party's (`_pin_to_statement`): the votes
  of Lewis R. Holding II, party to his family's 13D on First Citizens, went to Lewis R.
  Holding, who last filed in 2007.

Measured by a read-only replay over dev's 938 table issuers (2026-12-18, 642 tables):

| | |
|---|---|
| Statements read | 1,502 (before: 33 — dev already held what the old rule found) |
| Holders written that were not | 736 |
| … of a joint filing | 404 |
| … under 5 % as filed | 460 — a holder's last word, kept as any statement under 5 % is |
| … of 5 % or more | 157, of which the table names 83; 24 of the others are the old BlackRock, Inc., which `close-reported-by-parent` ends |
| … from an older 13D's cover | 31 (224 more were read and not written) |
| … that the table pass then ends | 50 |
| Index requests | 642 (before 246) |

**The base forms only.** The index answers a form with its amendments, and a list naming
`SC 13G/A` beside `SC 13G` returns the amendments alone. So every holder whose newest
statement is an original 13G was missed until 2026-11-28 (findings item 164: Slate Path
Capital's 11.7 % of Wolfspeed; 105 of 154 table-written holders).

**`ciks=<issuer>` matches the issuer as subject and as filer** (findings item 166).

- An issuer that files statements itself gets its own statements about OTHER companies
  back too — State Street 5,091 hits, Bank of America 3,083, nearly all their own. Read
  as "filers", those were the issuer's portfolio, and the 300 newest used up the cap
  before a statement about the issuer came.
- A hit names no roles. It lists the subject first, but that order is wrong in a few of
  a hundred hits, either way (two 13G/As about Verisign list Macquarie Bank before it).
- What holds is the hit's **SEC file number** — one per hit, the subject's: every
  statement about Verisign carries 005-54923 since 2003.
- `_hits_about` takes as the issuer's numbers those it opens at least as many hits of as
  it does not, and keeps the hits that carry one.
- The cap of 300 counts those; at most 3,000 hits (30 requests) are looked through for
  them, with a warning naming the issuer when that did not reach the end.

**An index that does not answer is not "nobody filed":** the rows are held back (`lost`)
and the pass reads the table again at its end, as for a lost name search.

Cost, measured: 409 index requests for the 336 companies and about two per statement
read — roughly 1,500 requests a rebuild.

#### A company without a table

Findings item 492; the user, 2027-01-02. `write_statements_in_force`.

Both readings above start from a table, and a fifth of the companies has none that is read
here. Of the 1,088 a 13D/G or table holding points at (the graph of 2026-12-31):

| | |
|---|---|
| With a table in force | 781 |
| Registered funds | 58 |
| Gone, and no table of their time | 45 |
| Numbers nobody reports under | 9: an old one of the company, a fund manager's |
| **Going on without one** | **195** |
| … whose newest annual report is a 20-F or a 40-F | 146: a foreign company states its holders there |
| … a 10-K | 24: partnerships, private funds, young companies |
| … that have filed none | 25: most were listed within the year |

Of the 195, 178 showed one holder in force or nobody, the one that had been scraped for
itself, as if the others held nothing. What those filed is at EDGAR all the same.

- **Which statements.** Those that speak for today (`maintenance.restated`): a 13D and a 13G
  filed since 2024 for five years, an older 13G for fifteen months. Nobody here can say that a
  holder has left but the holder, so nothing older is taken.
- **Nothing twice.** One request to the index of the company's filers, and nothing more where
  the graph has what they filed. An older statement than the one the graph has of a filer is
  not opened, and neither is one of a group's party from before its group's.
- **All in one call**, those the graph has among them, as the company's own scrape would: one
  total divides their counts (findings item 248), the parties of a joint report are not taken
  for holders of their own (item 93), and a holding its holder's own scrape left as filed gets
  the total of the others (item 480).
- **Who has left** says so in a statement of its own, and that ends what is read in the same
  call. So the statement the graph has is read beside a newer one of its filer: no table asks
  later who is still there.
- What a rule has ended stays ended (`settle_ends`).

It runs in the first half of the pass, `write-table-statements`, before the securities bridge,
and in the second only for a company whose index of filers did not answer. A company's own
scrape reads its statements itself. Not asked for are a registered fund, a company that is gone,
and a number that has neither a periodic report nor a registration of shares (`_reports_itself`):
Vanguard's 13G of April 2026 on Liberty Media stands under 0000869614, a number of the early
nineties, whose page would have shown a holder of today.

### Precedence, and the end

**Precedence.**

- Over a Form 4 count the table wins — beneficial ownership, not of record (user,
  2026-11-10). The table's claim (filing family `def14a`, with a stake) makes
  `stated_by_13dg` true, and the Form 4 reader yields to it as to a 13D/G.
- A 13D/G statement filed later takes the pair over.
- `proxy_write` (voting power, manual) leaves a holding the table wrote alone — a
  voting-only claim under the same key would erase the stake.

**The end.** A newer table that no longer names the holder ends the holding on its date
(`close_absent_from_table`, `until_reason` not_in_issuer_table); the table that wrote it
never does. Not a holding of a class the table's heading calls non-voting, nor one whose
class nobody named beside such a class (findings item 384): the table owes a list of the
VOTING classes' holders only (Regulation S-K, Item 403). News Corp's and Fox's name who
holds the Class B stock; Vanguard and Dodge & Cox hold the non-voting Class A.

**A founder who bears the company's name.** "Ralph Lauren" has the name key of RALPH LAUREN
CORP, so his row was taken for the company's own and passed over. A name with no legal
form is never the issuer's (`_table_holder_node`, findings item 384); "Flex Ltd." in
Flex's table still is.

### When a request was lost

#### Not after a scrape that lost its owners

Findings item 156.

What the code does:

- The issuer's own scrape applies its table — the holders and the closes — only when it
  read its owners (`runner_sec._owners_were_lost`).
- The class ends, which do not depend on them, are applied either way.
- The retry of a partial company applies the table, and so does the whole-graph pass,
  which reads the statements itself.

Why: "no statement covers this holder" is read off the statements the scrape has just
written. When the issuer's list of 13D/G owners was lost to the network
(`failed_sections` holds `13D/G owners`, the run is `partial`), none were written and
every holder of the table looks uncovered.

- Morgan Stanley's scrape of 2026-11-24 timed out on page 5 of that list: the proxy's
  "BlackRock, Inc." was written from the table, and the retry then read the 13G/A from
  BlackRock Finance — BlackRock twice.
- SmartStop's three table holders (2026-11-25) were taken over by their 13G/As in the
  retry and left their DEF 14A claims without an edge.

#### A holder nobody looked up is not a holder EDGAR does not know

Findings item 155.

A table holder with no node is looked up among EDGAR's registrants by its exact name; a
name the bulk list does not answer goes to the live index.

What the code does: `write_table_holders` counts a lost lookup apart (`lost`: the lookup
ran inside its own `collect_lost_requests`, which hands the loss on to the scrape's
count), and the callers act on it:

- the whole-graph pass (`close-absent-from-table`) reads such a table once more when it
  is through — minutes later — and prints one line per company: how many holders were
  not looked up, what the second reading wrote, and what is STILL NOT LOOKED UP; the
  command's last line counts those;
- the issuer's own scrape ends `partial` with the section `ownership table`, so the
  retry of partial companies takes it up, as for any lost section.

Why: when that request is lost — Wu-Wallace Family Trust on Figma and SailingStone on
Compass Minerals, two read timeouts in the rebuild of 2026-11-24 — the holder used to be
counted `unresolved`, like a name EDGAR has no registrant for, and nothing said the
table had a holder nobody had looked up.

### Measured on the scrape targets

2026-11-12, on the 64 scrape targets with a table (read-only guard): 204 rows of 5 % or
more.

| Rows | What happened |
|---|---|
| 187 | covered by a statement |
| 5 | shared |
| 11 | unresolved: MUFG, GAMCO's two spellings, the Johnsons of Franklin under their Form 4 spelling, three group rows, LifeStance's "Parties to the Stockholders Agreement", Better Home's BHFHC Distribution Trust, Skydance's Harbor Lights and Gerald Cardinale |
| 1 | a fund |
| **4 written** | BlackRock on Bank of America (6.9 %) and State Street (8.99 %), Vanguard on Sirius XM (5.4 %), Security Benefit Life on Franklin BSP Realty (100 % of Series H) |

Harbor Lights itself stays unwritten: EDGAR still names CIK 913264 "NATIONAL AMUSEMENTS
INC /MD/", so no registrant of that name exists and the graph has no node for it.

---

## The table's footnotes — kept, and read by a model (`proxy_footnotes.py`)

An ownership table lists the same shares more than once — a person and the company they
control, a subsidiary and its parent, two co-trustees — and only its footnotes say which
rows are one block. Warner Music's Class B reads 99.8 % + 99.3 % + 33.3 %.

Two rules that tried to tell without reading the footnotes were measured and rejected
(one dropped an independent holder in 8 of 28 tables; findings items 116(a), 134, 161,
163). So a language model reads them, behind four locks (the user, 2026-11-28/29).

### The four locks

#### 1. The model proposes, code checks

`proxy_footnotes.check`. Each relation — "row B's shares are counted in row A" — carries
a quote. It stands only when:

- both names are rows of the table in question;
- the quote is word for word in the text **after** the table (a table row proves
  nothing: two rows of equal share counts are a hint, not a statement);
- extent and grade are of the vocabulary.

The model writes no holder, no percent and no edge.

#### 2. A minimum model

- `FOOTNOTE_MODEL` (default `claude-fable-5-2`) is the one asked.
- An answer is *used* only when its model is at least `FOOTNOTE_MIN_MODEL` (default
  `claude-opus-5-5`) — ranked by family (Haiku < Sonnet < Opus < Fable/Mythos), then
  version. A model of no known family is never used.
- Each answer records its model, the prompt version it answered and who asked (`by`), so
  answers from other askers can be held to the same bar later.

#### 3. Nothing is asked twice, and nothing is asked by a scrape

- Every table the table pass reads leaves a record in the shared bucket,
  `footnotes/{cik}/{accession}.json`: the rows as read, the tables as text, up to 40,000
  characters of what follows them, and every answer — **whether or not a model is ever
  asked** (a better model can read them later).
- A rebuild reads the bucket and spends no token.
- The model is asked by `manage.py proxy-footnotes` only, and only about a class of a
  table that is in question (`in_question`) and has no answer by that model to the
  current prompt:
  - one that adds up past 100 % (`over_100`, over the rows the writer would write);
  - since findings item 174 (2026-12-17), one UNDER 100 % two of whose 5 % rows show a
    sign of being one block (`signs`). A table at 60 % with one 10 % block on two rows
    was never read, and the company's total counted the block twice.
    - **The same share count** on both rows (at least 10,000 — two holders of 5,000
      shares share a round number), read from the table's text.
    - **One footnote names both rows** — by the row's name, "Mr./Ms. Surname" for a
      person, a company's first two words; never one word alone.
    - The same PERCENT is no sign: Vanguard and BlackRock both at 5.8 % of Lumentum
      are two holders.
    - Only the rows of the pairs are put in question, with the sign named
      ("THE SIGNS" in the case). The prompt is its own (`SIGN_PROMPT`, its own version
      count): it says the sign is a reason to look, not a finding — and a change to it
      leaves the answers about the tables over 100 % in force. An answer records its
      `trigger` and the pairs.
    - Not every table: reading all of them is about four times the tokens, more names
      sent to the model and more chances of a wrong mark.
  - On dev's 34 stored tables (2026-12-17, no model asked): 4 over 100 %, 11 more with a
    sign (12 classes; 2 by the share count, 10 by a footnote) — at most 337,000 tokens
    for the 12 requests, the answers' upper limit included.

#### 4. A token budget

`footnote_model.py`. Every request is paid for, so each passes two limits first. It is
**one budget for every reader together** — the footnotes' reader, `statement-overlaps`,
`statement-explanations` ([13dg.md](13dg.md)), the [second reader](#asked-by-hand-in-batches)
of the table and any reader added later. `footnote_model` is the only module that imports the
SDK (a test holds that), and it has two doors: `ask` for one case, `send` for many at once. A
new reader brings its task, its answer's schema and the longest answer it may give through one
of them.

| Limit | Default | Counts |
|---|---|---|
| `FOOTNOTE_TOKENS_PER_RUN` | 500,000 | in + out, one run of a command (one process); `--token-limit` for one run |
| `FOOTNOTE_TOKENS_PER_MONTH` | 2,000,000 | per calendar month UTC, counted in the bucket under `footnotes/_usage/YYYY-MM/` — by every process and every environment that shares the bucket |

- A request is sent only when its **worst case** fits both: the text sent, **counted by the
  API** before it is sent (`messages.count_tokens` — free, no model is asked; plus 2 %,
  because the API calls its count an estimate), and an answer as long as the request allows
  (16,000 tokens for the two readers here; a batch reserves the worst case of all its cases
  together). A limit is never passed, and the pass stops
  there (exit 1, "stopped: the token limit per …"). Three characters a token, the estimate
  used before, is no bound for a text full of numbers; it is still what `--dry-run` prints,
  which asks nobody.
- The worst case is **reserved** in the ledger before the request, and replaced afterwards
  by what the API reports — also for an answer thrown away (a refusal, one cut off). The
  SDK's `messages.parse` raised on a cut-off answer before the count could be read, so the
  call is `messages.create` with the schema and the JSON is validated here.
- The ledger is **one object per request** (one per answer of a batch), its numbers in the key
  (`….reserved-17020.json`, then `….spent-1000-40.json`): nothing is read, changed and
  written back, so two commands at the same moment cannot lose each other's entry. The
  reservation is written first and the month checked after, so each sees the other's: both
  may stop, both can never pass. The month as one file (`footnotes/_usage/YYYY-MM.json`, how
  it was kept before) still counts.
- Whatever goes wrong errs high: a reservation that could not be replaced or removed stays
  counted, and so does one whose answer never arrived (a lost connection does not say
  nothing was answered and paid for). Only a request the API refused gives its
  reservation back.
- With the bucket off, a ledger that cannot be listed or read, an entry in it nobody can
  count, a count the API cannot give, or an entry that could not be written, nobody is asked.
- `--dry-run` prints the open requests and their estimated worst case; every run ends with
  what is left.
- These are a second line: the hard limit is the spend limit of the API account.

### A relation's grade and extent

- The grade is **`stated`** (a footnote says it outright, naming both parties) or
  **`inferred`** (the model joined a footnote with a matching share count or percentage,
  or with a party it does not name — Blavatnik's "entities over which Len Blavatnik …
  exercises … control").
- The extent is `full`, `same_block`, `partial` or `unclear`.

### Measured

On 25 tables over 100 % (2026-11-22/28, by hand against the filings):

| Model | Relations found |
|---|---|
| Claude Fable | 45 twice running, identical in all 25 tables, none wrong |
| Claude Opus | 40, the same 40 twice |
| Claude Sonnet | 33 and 36, missing six and quoting table rows for two — hence the minimum |

The production prompt (version 2, with the grade) gave 49 relations, none dropped by the
check, 24 stated and 25 inferred.

Not resolvable from the text: a link stated only in a director's biography far from the
table.

### What is sent

What is sent is public filing text, which names people: Anthropic is a processor (record
of processing, pamten-legal). A refusal, a cut-off answer or an API error stores nothing
— the table stays as filed.

### What the answers do

`table_pass.mark_counted_in`, `proxy_footnotes.counted_in`.

The table pass — the issuer's own scrape and `close-absent-from-table`, so every rebuild
— reads the filing's record from the bucket after it wrote the table's holders, and puts
the relations in force on the holders' open edges:

- `counted_in` (the other owner's id), `counted_in_extent`, `counted_in_basis`,
  `counted_in_quote`, `counted_in_via`, `counted_in_model`, `counted_in_source_url`,
  `counted_in_read_from` (`table`).

No model is asked there, and a table nobody asked about marks nothing.

#### Only `full` and `same_block` relations are applied

`partial` and `unclear` stay in the bucket.

#### A row is an owner by a strict match only

The owner is the node the table pass wrote the row on, the node of the statement that
covers it, or a statement holder of the same whole name (`_same_holder`).

For a person the same whole name includes another spelling of it (findings items 215,
220):

- Where the strict match finds nobody, the row goes to the one person holder the proxy's
  name stands for by `sec_roster.match_owner` — the matcher the proxy's seats use.
- It matches the surname and the first name or a nickname of it ("Jeff T. Green" ~
  "Jeffrey T. Green", whose 50.2 % of The Trade Desk's votes the table states), degrees
  and a title tail left out, a middle initial and a "Jr." deciding where two holders
  answer.
- Another given name is another person (Sarah and Steven Conine).
- A company that bears a person's alias is not asked.

#### The nearest owner above

With no node for a row in between, the link runs through it (`counted_in_via`), on both
footnotes' words; the chain is `inferred` once one link is.

Warner Music's EH is inside AIEH and AIEH inside Len Blavatnik's row: without a node for
AIEH, EH is counted in Blavatnik's.

#### A mark no longer true comes off

- One from an older table: always.
- One from this table: when its record was read and no longer says so.
- One another holder's statement put there (`counted_in_read_from = "statement"`, see
  *The same shares in several holders' own statements*): never.
- A bucket that did not answer changes nothing.

#### The stake stays as filed

- The total (`ownership_summary._looked_through`) leaves out a holder marked as counted in
  another *listed* holder with a stated stake of the same security that is not smaller
  (one point of tolerance: the rows can be of different days).
- Of holders counted in each other in a ring, the largest stays.
- The rebuild kit's over-100 % check sums the same way, and its snapshot lists the
  marked holders (`counted_in`).
- The holder stays in the list with its own percent. The profile's
  `ownership.counted_in` names each one left out and the owner whose stake counts it
  (`[{owner, in}]`, ids), so the panel says on the row why the total is lower than the
  rows' sum.
- A marked holder that IS added (a partial overlap, a larger stake, the other owner not
  listed) is not named there.

### The same shares in several holders' own statements

Findings items 134(3), 170.

A holder's statement of beneficial ownership counts every share the holder can vote or
sell, whoever else reports it too — and no table sets these holders side by side.

- América Móvil's CEO files a Form 3 whose row "By Spouse" is 29,762,794,676 Series B
  shares. Its footnote says they are the Control Trust's 17,742,515,522, Control
  Empresarial's 10,933,355,873, GFI's 196,009,735 and his spouse's own. Those three
  holders file their own statements, and the Series B added up to 103.3 %.
- At Dick's Sporting Goods three Schedules 13D each count Overbrook235 LLC's 12,056,390
  shares.

The footnote reader above reads ONE filing; `app/scraper/statement_overlaps.py` reads
the statements themselves, with the same model, minimum, budget and bucket.

#### Which companies are looked at

`find_cases`; no model is asked about the rest.

The holders are the open, non-stale edges with a stated percent from a Schedule 13D/G or
an ownership form (Forms 3/4/5), 0.1 % and more, by security:

- **`over_100`** — one security's holders add up past 100 %: all of them, the largest
  twelve.
- **`count`** — one holder's share count (10,000 and more) stands, as a number of its
  own, in ANOTHER holder's insider statement (a Schedule 13D or a Form 3/4/5; not the
  same filing): the holders such findings connect. Dick's adds up to less than 100 % and
  is found this way. An institution's 13G is not searched: it never names an insider's
  block.

On dev (2026-11-29) that is 4 cases among 780 companies — América Móvil, Dick's, INR
NewCo, Symbotic — after reading the insider statements of every company with two holders
(two minutes from our copy of the filings).

#### What is sent to the model

The primary document of each holder's statement, as text (`statement_text`):

- a structured filing: one `field: value` line per field, footnotes and remarks as lines
  of their own;
- an older one: its running text;
- 20,000 characters at most.

**Addresses, phone numbers, signatures, the filer's EDGAR credentials and the
notification contacts are left out**: they say nothing about who owns what, and a Form 3
carries a person's address.

#### The check

`check` — a relation "A's shares are counted in B's" stands only when:

- both names are holders in question, standing on **different** statements (one filing
  gives each of its filers its own count);
- the quote is word for word in **one passage** of one statement — one line of a
  structured filing, so no quote runs from one field into the next — and is prose, not a
  line of figures;
- the share counts bear it out: for `full`, A reports no more shares than B (1 % of
  tolerance) **and A's count stands in B's statement**; for `same_block`, the two counts
  are one.

The case: Carlos Slim Domit's Form 3 says he "may be deemed to beneficially own the
Series B Shares held by" Control Empresarial; his count is a fifth of theirs, and the
relation is dropped.

Measured on dev's four cases (2026-11-29, Claude Fable, one answer each):

| Case | Result |
|---|---|
| América Móvil | the Control Trust, Control Empresarial and GFI inside the CEO's count, stated; four relations about the Slim sons dropped by the counts |
| Dick's | Overbrook235 inside both persons' counts, stated; the two persons overlapping each other `partial` |
| INR NewCo and Symbotic | independent (each statement counts the filer's own exchangeable units, Rule 13d-3(d)(1)) |

#### The record

- `footnotes/statements/{digest}.json` holds the holders (name, percent, count, form,
  statement), each statement's text and every answer.
- The digest is of the holders' names and the accessions of their statements, so it
  outlives a rebuild's new node ids, and a holder's newer statement is another case.
- `footnotes/statements/_index.json` names the cases kept.
- The model is asked by **`manage.py statement-overlaps`** only (`--dry-run`,
  `--company`, `--limit`, `--model`, `--again`, `--token-limit`; it needs the scraper
  flags, it reads EDGAR).

#### What the statement answers do

**`manage.py mark-statement-overlaps`** — a finishing step after the scrapes
(`app/finishing.py`, last, after `mark-stale`), no model and no EDGAR.

- It puts the `counted_in*` mark on the inner holder's open edge, with
  `counted_in_read_from = "statement"` (the table reader writes `"table"`), and takes
  off every statement mark no stored case supports any more.
- A relation is in force only while BOTH holders still stand on the statements the case
  read (found by name and accession). A holder who files again, or sells, takes the
  relations about it out of force, and the next `statement-overlaps` run makes the new
  case.
- A holder inside several others is marked as counted in the largest.
- Each reader sets and clears only its own marks; where the issuer's own table already
  says where a holder's shares are counted, the table's mark stays.
- With the bucket off or unreadable no mark is touched.

Not solved by this: two holders whose counts overlap only in part (Dick's two persons,
who share the trusts' 12,056,390 shares and each hold a few of their own) — `partial` is
stored, and the total still adds both.

---

## The table read a second time, by a model (`second_reader.py`)

`proxy_statement.py` reads an ownership table by rules, and every year's layouts need new
ones. By December 2026 fifteen findings had been about one more way to lay a table out, and
ten more causes were known (findings item 463).

So a table may be read twice: by our own reader as always, and by a language model that is
shown its cells. Where the two say the same, nothing changes. Where they differ, the model's
cells count, and what is written from them says so (`read_by_model`, see *How surely it was
read* in [data-model.md](../data-model.md#how-surely-it-was-read--read_from)).

A table nobody asked about is read as before. So is every table when there is no key, no
bucket, or an answer that cannot be read.

### The model points, code reads

`case_of` cuts the tables out of the filing that may state who owns the company, with the
words in front of each. The choice is wide on purpose: about a table left out here nobody is
asked. `as_text` numbers every cell:

```
=== TABLE T75 ===
WORDS BEFORE: …Security ownership of certain beneficial owners and management
R0 | C0 Name | C3-5 Shares Beneficially Owned | C6-8 Percent of Class
R3 | C0 Example Capital, L.P. (1) | C3-5 12,345,678 | C6-8 11.2%
```

The answer names cells, never a figure: "the holder's name stands in T75R3C0 and reads *Example
Capital, L.P.*, the percentage is T75R3C6, of one class, its shares are T75R3C3". The figures
are then taken out of the cells by the code that takes them out of our own reader's
(`_parse_pct`, `holder_name`, `holder_stake`), so a stake, its class and the votes mean the
same whoever found them.

The cells as sent are kept with the answer and the figures are taken from them anew at every
reading. A better check needs no new question, and a change to how our reader cuts a table
moves no cell number.

### What is checked

`_refused`. A holder of the answer counts only when:

- its name stands word for word in the cell it points at;
- each percentage is one, stands in the same table, to the right of the name, in the name's
  row or below it, and above the next holder's name;
- the shares it goes with stand in the row of the percentage;
- the security it names is in the text that was sent;
- the heading above the figure does not say something else: a share of the votes needs one
  that speaks of votes, a share of a class one that does not, and a heading that names a
  security names the same one. A table printed in parts has its headings over the first one
  alone, and a part without any is read by those of the part before it, where both have the
  same number of columns: Duolingo's two founders stand in a second part, and their 40.0 and
  35.8 % of the votes had nothing over them.

A holder that fails stays as our own reader has it, and the command prints why.

One check refuses nothing by itself (`_unfit`). Of one security in one table, shares divided by
the percentage give the same total on every row, so a percentage far off that total was
probably taken from another column. But a holder whose shares include convertible ones is off
by them and right (EchoStar, LENSAR). Such a percentage counts only where our own reader has it
too.

**A figure can stand beside a name and be no stake.** The answer points at every percentage the
table has for a holder, as it was asked to. Which of them says what the holder owns, code
decides (findings item 487). Of the 2,817 holders of the first 651 tables these rules touch 20:

| The table | What counts |
|---|---|
| splits a holder's figure into lines below the name: Reddit's founder 7.4 % of the Class B, "Shares subject to voting proxy" 89.7, "Total" 97.1 | the line of the name. The others' shares stand in rows of their own, and with the total all votes together came to 141 % |
| gives a holder a line for each class, with the address beside the later ones: John C. Malone has 2.6 % of Liberty Global's Class A beside the name, 67.8 % of its Class B beside "c/o Liberty Global Ltd." (findings item 491) | each class once, by its first line, where the line names it. The class of the name's line once more splits that one |
| gives the holder one share of a class that is there for its votes: 50 % of IREN's "B Class", beside 3.22 % of the ordinary shares, 19.76 % of the votes | the ordinary shares and the votes. Without a column of the votes the small class stays: a few thousand shares can hold them all |
| has a group's row and one of the holder's own: "trusts established by Brian Armstrong with Independent Trustee" 24.0 %, Brian Armstrong 62.5 (Coinbase) | the holder's own row. Whose the group's is, nobody says |
| is printed twice, today and as if the preferred had been converted: 1.6 %, then 8.0 (Jasper) | the first, as in our own reader. A second table about another class counts beside it |
| gives percentages of a class with next to no shares, made of options: 48.4 % of Constellation's 26,000 Class 1 shares for somebody who owns none | only what our own reader has too. The sign is that the rows come to no common total, 27,000 on one and 313,000 on another. Shares that are held do |

A cell can hold a line for each class: Lamar has "165,035 10,557,835" beside "* 73.22% (8)". The
count is taken from the percentage's line (`_shares`).

### Two readings made one

`second_reading`, row by row:

| The two readings | What counts |
|---|---|
| say the same: stake, class, votes, names | our own row, without a mark |
| differ | the model's cells, marked |
| only the model has the row, with 5 % or more | the model's cells, marked |
| only ours has the row | our own row |
| under 5 % | our own row |

**The model adds and corrects, it takes nothing away.** An empty or careless answer therefore
changes nothing. In the test four rows were no holders of the company, and the model was right
to leave them out: Kayne DL 2021's beside Kayne Anderson BDC's, Flex's in the table of the
company it had spun off. They stay in the reading all the same. None of them finds an owner in
the graph.

A class the model does not name is no contradiction, since it says "nothing names it".

### What the second reader does not do

- **It ends no holding.** The names it saw, the small holders' too, are added to those the
  table names (`named`), so it can keep `close_absent_from_table` from ending a holding, never
  make it end one.
- **It adds no person.** A row becomes an owner by the rules every table row goes through
  (*Which rows are written*): a person only where the graph has them already.
- **It does not date the table.** `table_day` does ([The day the table speaks
  for](#the-day-the-table-speaks-for)). It agreed with the model in 66 of 67 tables and was
  right in the last.
- **It is not asked about a registered fund**, whose table is not written either.

### Asked by hand, in batches

Only `manage.py second-reader` asks (`second_reader_ask.py`), never a scrape and never a
rebuild. It goes over the companies the table pass reads and asks about each newest table
this model has not answered yet. How the answers are kept and the batches sent stands in two
modules that know nothing of tables: `model_answers.py` (`Shelf`) and `model_run.py` (`Run`).
The reader of the announcements who leaves uses them too
([insiders.md](insiders.md#item-502-read-a-second-time-by-a-model-departure_readerpy)).

- **The answers wait in the shared bucket**, `footnotes/tables/{cik}/{accession}.json`: the
  cells as sent and every answer with its model, its prompt version and its tokens. They reach
  the graph with the next table pass: a scrape of the company, `close-absent-from-table`, or a
  rebuild.
- **A minimum model**, `MIN_MODEL` (`claude-opus-5-6`), the one the test below was made with.
  It is also the one asked, unless `--model` names a better one.
- **Many tables go as one batch** (`footnote_model.send`), at half the price. As many go as fit
  both token limits by their worst case.
- **A batch that was paid for is not lost.** Its record lies in the bucket
  (`footnotes/_batches/`) until its answers are kept. A run that broke off, or stopped waiting
  after 90 minutes (`--wait`), leaves it to the next one, which fetches it before it asks
  anything new. The API keeps answers for 29 days: the tables of a batch nobody fetched by then
  are open again.
- **A batch is sent once.** The SDK repeats a request whose answer did not come, and there is no
  key that makes a batch safe to repeat: one that did arrive would be paid for twice. When the
  connection breaks at that moment, the run stops and says to look in the Console first.
- **An answer that is none** (a refusal, one cut off) is kept as such, and not asked again
  without `--again`.
- `--dry-run` says how many tables would be asked about and the most it could cost, and asks
  nobody.

What is sent is a public filing's tables, which name people and give some holders' business
addresses. Anthropic is a processor (record of processing, pamten-legal).

### Measured on 100 tables

2026-12-29, each table read twice by Claude Opus 5.6. Every row on which the two readers
differed was compared with the filing by hand; where they agreed, both were taken as right, so
a mistake both make would not show.

| Reader | Holders of 5 % and more as filed, of 432 |
|---|---|
| our own | 384, and 403 after two fixes the test led to (findings items 387, 425) |
| the model | 432, in both runs |

- The checks refused none of the holders the model named in either run.
- Its cells counted for 32 rows. Twelve stood in registered funds' tables, about which nobody is
  asked now. The other 20, at 13 companies: eleven names ("Thomas Kaplan Chairman of the
  Board"), four shares of the votes, four classes and one stake (Figma's founder, 98.1 % of
  Class B where ours read 65.8 %).
- Then the answers were spoiled on purpose, one holder at a time. Pointed at the figure of the
  row below, 350 of 376 changed nothing: refused, and our own reader had the holder. In 19 the
  row fell back to our own reading, which was not as filed. 7 got through, most of them where a
  table names the same holder twice.
- A table took about 3,000 tokens in and 500 out in the median, the largest 15,700 and 9,100.
  All 714 of dev's tables would take about 2.9 million, more than a month's limit.
