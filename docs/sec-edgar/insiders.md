# SEC EDGAR: Executives — Form 3 / Form 4

Part of [the SEC EDGAR scraper notes](../sec_edgar_scraper.md) — officers, directors and their holdings of record.

- [Executives — Form 3 / Form 4](#executives--form-3--form-4)
  - [What these forms are](#what-these-forms-are)
  - [The holding, and the class it is a holding of](#the-holding-and-the-class-it-is-a-holding-of)
    - [The last row per security](#the-last-row-per-security)
    - [A filing that states no position does not end the holding](#a-filing-that-states-no-position-does-not-end-the-holding)
    - [A count of one class is divided only by the count of that class](#a-count-of-one-class-is-divided-only-by-the-count-of-that-class)
  - [A vehicle several insiders report is one owner](#a-vehicle-several-insiders-report-is-one-owner)
    - [The vehicle rule](#the-vehicle-rule)
    - [The guard](#the-guard)
    - [The limits](#the-limits)
  - [Of record versus beneficial — a 13D/G statement beats the Form 4 count](#of-record-versus-beneficial--a-13dg-statement-beats-the-form-4-count)
    - [The 13D/G rule](#the-13dg-rule)
    - [Where two edges of the pair meet](#where-two-edges-of-the-pair-meet)
  - [Fetching Form 3/4 filings](#fetching-form-34-filings)
  - [Primary document path caveat](#primary-document-path-caveat)
  - [Archive URL](#archive-url)
  - [XML parsing](#xml-parsing)
    - [A title can name several offices](#a-title-can-name-several-offices)
    - [The title box can say "See Remarks"](#the-title-box-can-say-see-remarks)
    - [A title can go on in the remarks](#a-title-can-go-on-in-the-remarks)
    - [The owner's name](#the-owners-name)
    - [A person's only — a company is kept as filed](#a-persons-only--a-company-is-kept-as-filed)
  - [Which insiders — the last 15 months](#which-insiders--the-last-15-months)
    - [Why Form 5 too](#why-form-5-too)
    - [Why the scan guard is 1,000](#why-the-scan-guard-is-1000)
    - [Why a window and not a document count](#why-a-window-and-not-a-document-count)
    - [Who the window misses](#who-the-window-misses)
  - [A board without grants — the proxy's roster (`sec_roster.py`, findings item 115)](#a-board-without-grants--the-proxys-roster-sec_rosterpy-findings-item-115)
    - [The name match is strict](#the-name-match-is-strict)
    - [The start](#the-start)
    - [Only where silence is the rule](#only-where-silence-is-the-rule)
    - [Outside directors only](#outside-directors-only)
    - [No holding](#no-holding)
    - [Not found, and measured](#not-found-and-measured)
  - [People the window misses — the person-centric pass](#people-the-window-misses--the-person-centric-pass)
    - [Who is asked, and in which order](#who-is-asked-and-in-which-order)
    - [Only the living are asked](#only-the-living-are-asked)
    - [When the pass runs](#when-the-pass-runs)
    - [Finding the person on EDGAR](#finding-the-person-on-edgar)
    - [What is written, and on whom](#what-is-written-and-on-whom)
  - [When a seat began — Form 3](#when-a-seat-began--form-3)
    - [The older index pages](#the-older-index-pages)
    - [A date the whole board shares is the issuer's event](#a-date-the-whole-board-shares-is-the-issuers-event)
  - [When a seat ended — "Former …" Form 4s and 8-K Item 5.02](#when-a-seat-ended--former--form-4s-and-8-k-item-502)
    - [A Form 4 whose relationship is "Other: Former Chief Financial Officer"](#a-form-4-whose-relationship-is-other-former-chief-financial-officer)
    - [The box "no longer subject to Section 16"](#the-box-no-longer-subject-to-section-16)
    - [Form 8-K, Item 5.02](#form-8-k-item-502)
    - [Item 5.02 read a second time, by a model (`departure_reader.py`)](#item-502-read-a-second-time-by-a-model-departure_readerpy)
    - [Which record said so](#which-record-said-so)

---

## Executives — Form 3 / Form 4

### What these forms are

Any officer, director, or 10%-or-greater shareholder of a public company must report
their trades and holdings:

- **Form 3** — initial statement of beneficial ownership (filed when someone first
  becomes an insider)
- **Form 4** — report of a change in ownership (filed within 2 business days of each
  trade)

Both forms are structured **XML** with a fixed schema. This is far more reliable than
scraping DEF 14A proxy HTML, which is narrative and inconsistently formatted.

### The holding, and the class it is a holding of

#### The last row per security

`_form4_holdings`.

- A Form 4's rows are in order and each states the position *after* it. So the **last
  row per security** is what the filing leaves the filer holding — not the largest value
  across rows, which is the position midway through.
- Direct and indirect positions in the same security (a trust beside the person) are
  summed.
- Derivative-table rows count only when they are plainly a class of common stock:
  Berkshire's Class A is convertible into B, so its filers list their Class A in Table
  II. An option, a unit, a right or a note is not a share held.

The case: Warren Buffett's Form 4 of 15 July 2026 converts 8,000 Class A into 12,000,000
Class B ("owned following": 12,001,162) and gives the B away in four gifts (…1,162). The
largest value was the moment before the gifts.

#### A filing that states no position does not end the holding

Findings item 160.

A grant of restricted stock units or options is filed on a Form 4 with Table II rows
only, and none of them is a share: it says nothing about the common stock the insider
holds.

What the code does:

- An insider whose newest filing has no position row takes the holding of their newest
  older filing in the insider window that has one (`_take_holding`).
- The role and its seat stay the newest filing's.
- The OWNS edge carries the filing that states the shares (`holding_url` /
  `holding_date`, `holding_source`), and so does a shared vehicle.
- A row of 0 — sold out — is a position, and ends it.
- The end of the shares ends it too, as it ends a 13D/G's: see *When the shares ceased to
  exist* in [the 13D/G notes](13dg.md#when-the-shares-ceased-to-exist--a-mergers-25-nse-a-takeovers-form-15).
- The person-centric lookup (`fetch_insider_holding`) passes a grant-only Form 4 the
  same way.

Why: Valvoline's officers filed such Form 4s on 2026-11-25 (FY 2027 RSUs). Taken as
their newest position, seven holdings stated on 2026-11-23 and 2026-06-03 were gone.

Measured on 14 issuers (361 insiders): 5 changed, each from no holding to the one an
older filing states.

#### A count of one class is divided only by the count of that class

`stake_for`.

The issuer's counts come dated and per class (`SharesOutstanding`,
`fetch_shares_outstanding_detail`):

- the plain `dei:EntityCommonStockSharesOutstanding` series when its last value is no
  older than fifteen months before the day of the scrape AND the issuer's newest report
  is one of the filings the series has a value from;
- else the newest 10-Q/10-K cover, whose per-class facts are told apart by their XBRL
  context (`us-gaap:CommonClassAMember`) — where it has counts dated no earlier than the
  plain value;
- else the plain value: the cover tag's, then the balance sheet's
  (`us-gaap:CommonStockSharesOutstanding`).

A young value is not a live series (`sec_shares._stopped`, findings item 329). A company
that goes public, or adds a class, states its counts per class from then on, and no plain
series carries those: the last plain value stays under fifteen months old for a year. HMH
Holding's was the 1,000 shares of the shell before its IPO (cover: 12,201,501 Class A,
31,891,652 Class B); Ethos Technologies' eleven insiders were divided by December's
16,647,000 shares where Class A is 41,983,603. The balance-sheet tag is a different count
even when it is current — the quarter's end, and all classes together where there are
several (Alphabet's 12,294,000,000) — so beside it the cover is always asked. The check
costs no request where the cover tag is live: the filer's record is the scrape's own.
The count of a past day (`SharesOverTime.at`) asks the same of the report filed last
before that day.

Two things stay on the plain value: a 20-F filer's count (its cover counts the underlying
shares, `underlying`), and an issuer whose cover counts a class under a name of its own
that nobody can say is part of the ordinary shares or beside them (`_ordinary_only`) —
Sunoco's 136,896,738 "SUN" units beside 67,927,978 unnamed ones.

Only a fact that counts a class of the issuer's own shares is taken from a cover
(`sec_shares._classes_from`, findings item 329):

- A fact on another axis and on no class axis is somebody else's number: the shares of a
  co-registrant (`dei:LegalEntityAxis`, `srt:ConsolidatedEntitiesAxis` — Lamar Media's 100
  shares on Lamar Advertising's cover, the three utilities on PPL's), or the count repeated
  as a subsequent event (Service Corporation).
- The class axes are `StatementClassOfStockAxis`, IFRS's `ClassesOfShareCapitalAxis` and
  `ClassesOfOrdinarySharesAxis`, and the equity-components axes some filers use for the
  same thing.
- The total stated beside its classes is no class. ZKH's cover states Class A, Class B and
  their sum as `us-gaap:CommonStockMember`; Baozun states the sum on the equity-components
  axis, Amer Sports without any. An unlettered count equal to the other ordinary classes
  together is left out; one that is not (Constellation Brands' Class 1, TPG's non-voting
  shares) is a class. A sum may also name the classes it is of (`_SEVERAL_CLASSES`, findings
  item 330): FinVolution's `CommonClassAAndClassBMember`, beside each class alone.

- A company with tracking stocks counts a class A, B and C of each (`_class_keys`, findings
  item 350). They are two stocks with one letter, so each class goes under the stock's name
  ("LibertyLiveGroup C"); added up by the letter, Liberty Media's cover of 2025-08-07 had
  287.4 M shares of a "Class C" that is 223.6 M of Formula One's and 63.8 M of Liberty
  Live's. A class A may stand without its letter: `…CommonClassMember` beside
  `…CommonClassBMember` is A.

- What is no share is no class (`sec_shares._class_key`, findings item 330): warrants,
  exchangeable units, the general partner's units and a "fully diluted" sum. BlackRock's
  cover states 154,423,421 shares, a subsidiary's 7,606,927 exchangeable units and the two
  together as 162,030,348 — 324 M added up, twice the company; Restaurant Brands' its
  102,926,279 partnership exchangeable units beside 348,350,731 shares.
- A domestic filer's preferred stock (a 10-Q or 10-K cover) is another security, not a
  class of its shares: USA Rare Earth's 1,224,351 Series A preferred beside 375,319,930
  common. A 20-F filer's preference share stays a class of its own — it can be the share
  that is listed and that holders report on (Brazil), and the name alone does not say.
  So do the classes whose names say nothing: special, golden and series shares.

What goes on the edge: the class with the largest percentage (`share_class`), the count
of that class (`shares_outstanding`) and the cover's date (`denominator_date`).

- A title naming no class, or a class the issuer does not state, gets no percentage on a
  multi-class issuer. A "Series C Common Stock" names Class C (`share_class.series_letter`).
- An unclassed issuer total divides any title, as before.
- The 13F path keeps the total.

Why: Berkshire's plain series ended in April 2011 — it reports per class since — and its
last value, 941,481 Class A shares, divided Buffett's 12,001,162 Class B count into a
stake of **1,274 %**. Now: 188,290 Class A of 488,450 = 38.5 %.

### A vehicle several insiders report is one owner

Findings item 111; the panel's over-100 % flag of item 110 showed it.

A Form 3/4 lists each position on its own row: the shares held directly, and each
indirect one with the words naming its holder ("By Control Trust", "By Spouse"). Each
insider's edge sums them. A family's shared vehicle is in every member's filing, so the
sum counted it once per member.

The case — America Movil's Form 3s of March 2026 by Carlos and Patrick Slim Domit each
list these Series B shares (Vanessa Hajj Slim's the Control Empresarial one), and the
family held 169 % of the class:

| The words | Shares |
|---|---|
| "By Control Trust" | 17,742,515,522 |
| "By Control Empresarial Trust by Control Empresarial" | 10,933,355,873 |
| "By GFI" | 196,009,735 |

#### The vehicle rule

Since 2026-11-12 (the user's choice: the vehicle is the owner).

An indirect position that two or more insiders of one issuer report **alike — the same
security, the same words, the same count to the share** — is written once, from a node
named as the filers name the holder ("Control Trust", "GFI"), and taken off each
insider's holding (`sec_insiders.split_shared_blocks`, in the issuer's insider scan).

Two conditions:

- it is at least 0.1 % of its class (`VEHICLE_MIN_PCT`);
- its words name a holder. "See footnote" does not, and neither do words that say only what
  kind of holder it is: "LLC", "Family Trust", "401(k) Plan" (`sec_insiders._A_KIND`). Of the
  1,141 wordings with a capital in the 6,729 stored forms that list such a position, 223 say no
  more than that.

What follows from it:

- An insider — a person, or a company such as a fund's general partner — whose filing
  held nothing else keeps no Form 4 edge of their own; the vehicle's edge carries what
  it said.
- The vehicle node is found among the issuer's own vehicles only
  (`runner_sec._write_shared_vehicles`, `_upsert_entity_by_name(by_name=False)`): "GFI"
  is how these filings name Grupo Financiero Inbursa, and a name search would hand it
  any GFI.
- The person-centric lookup, which reads one person's filing at a time, takes a known
  vehicle out by its name, class and count (`sec_insiders.without_vehicles`).

#### The guard

The guard read the insiders of the 83 issuers dev holds Form 4 stakes in: identical
counts at 7 of them. The floor and the name keep exactly the shared holders and drop the
coincidences.

| Kept as a vehicle | Left as filed |
|---|---|
| America Movil's three blocks | TSMC's officers each hold 7,036 or 20,190 shares "LTI Trust" (equal grants) |
| Molson Coors' Adolph Coors Company LLC | Wells Fargo's 893.67 "Through 401(k) Plan" (three people) |
| five of Innovex's Amberjack and Intervale funds (reported by two of their general partners) | two unrelated insiders 2,000 "Spouse" |
| | Alignment Healthcare's General Atlantic funds write "See footnote" |
| | NYT's Sulzberger family a bare "trust" |
| | a couple at TWFG 342,362 shares "By LLC", which stood there as an owner called LLC |

#### The limits

- People are not linked to the vehicle: the filings call them "trust participants" in a
  footnote, and footnotes are not read — each filer words them differently (the user,
  2026-11-12).
- The same limit leaves a vehicle hidden in another position as filed: Daniel Hajj
  Aboumrad reports the three blocks inside "By Spouse" 29,762,794,676, which only his
  footnote breaks down, so America Movil still sums a little over 100 % (55 % without
  his position).

### Of record versus beneficial — a 13D/G statement beats the Form 4 count

A Form 4 reports what is registered to the insider. A Schedule 13D/G reports what they
*beneficially own* — voting and dispositive power, the number the SEC's own 5 % and 10 %
lines are measured against, with the filer's disclaimers applied. The two can differ a
lot.

The case — Elon Musk and Tesla:

| Filing | Shares | Percent |
|---|---|---|
| Form 4 of 17 June 2026 | 1,123,324,786: 413.2 M in his trust, 286.4 M restricted shares from the 2018 award he had just exercised, and 423.7 M restricted shares of the 2025 CEO Performance Award | 28.4 % by the 10-Q count — "controlling" by the 20 % line, a control he does not have |
| 13G/A (amendment 17, same day) | 699,580,882 | **19.9 %** |

The 13G/A says why the 423.7 M are left out: he disclaims beneficial ownership, they sit
under a voting agreement with an irrevocable proxy to Tesla's secretary, and they vest
in 2033 or 2035 only if the tranches are earned. The Form 4 reader cannot read that
footnote; the 13D/G already has.

#### The 13D/G rule

**Where the holder has filed a 13D/G that has not ended, that is the stake**
(`sec_writer.stated_by_13dg`, asked at all three Form 4 write sites in the runner: the
officer/director with shares, the 10 % owner that is a company, the person-centric
pass).

- The Form 4 sets the stake only for insiders who file no 13D/G — most officers and
  directors.
- The 13D/G is then the whole statement, count and percentage and date: a Form 4 count
  beside a 13D/G percentage would not add up.
- The cost is that a trade shows only when the next 13D/G amendment lands (within 45
  days of a year-end for passive filers; promptly for a 13D filer's material change),
  which is right for a map of control.
- A 13D/G that reported an exit (`until`) no longer speaks for the pair, and the Form 4
  writes again.
- The run notes each yielded holding (`insider owner (13D/G states the holding)`),
  writes nothing for it.

#### Where two edges of the pair meet

The rule also holds where two edges of the pair MEET rather than where one is written: a
person merge folding the duplicate's edge onto the survivor's, and a detach falling back
to another claim (`owns_merge.statement_rank`, a step of `answer_rank` below
credibility: a Form 3/4 ranks under an open 13D/G of the same source).

Why: before, the later date decided there, and the rebuild of 2026-11-07 showed it. A
Form 4 found for a person's Wikidata node landed beside the 13G/A on their EDGAR node,
and the merge kept the Form 4 — Marcos Galperin → MercadoLibre 0.0001 % (13G/A 1.7 %),
Antonio Gracias → SpaceX, Joseph Tsai → Alibaba (findings item 73).

### Fetching Form 3/4 filings

The company's submissions JSON lists all its recent filings:

```
GET https://data.sec.gov/submissions/CIK{cik}.json
```

Response structure (relevant fields):

```json
{
  "filings": {
    "recent": {
      "form":            ["4", "4", "3", "4/A", ...],
      "accessionNumber": ["0001234567-24-000001", ...],
      "primaryDocument": ["form4.xml", "xslF345X06/form4.xml", ...]
    }
  }
}
```

Filter for `form` values `3`, `4`, `3/A`, `4/A`. Deduplicate by the filer's CIK (first
10 digits of accession, stripped of dashes) to get one entry per insider — the most
recent filing has their current title.

### Primary document path caveat

Some entries in `primaryDocument` are prefixed with an XSLT stylesheet path, e.g.
`xslF345X06/form4.xml`. When fetched, this path serves an HTML-rendered version, not the
raw XML. Strip any leading `something/` prefix to get the actual filename:

```python
primary_doc = primary_doc.split("/")[-1] if "/" in primary_doc else primary_doc
```

### Archive URL

Form 3/4 filings are stored under the **issuer's CIK** in EDGAR Archives, even when the
accession number's leading digits are a filing agent's CIK:

```
https://www.sec.gov/Archives/edgar/data/{issuer_cik_int}/{accession_no_dashes}/{primary_doc}
```

Use the issuer CIK (the company being investigated), not the CIK embedded in the
accession number.

### XML parsing

Key fields in Form 3/4 XML:

```xml
<reportingOwner>
  <reportingOwnerId>
    <rptOwnerName>COOK TIMOTHY D</rptOwnerName>
  </reportingOwnerId>
  <reportingOwnerRelationship>
    <isOfficer>1</isOfficer>
    <isDirector>0</isDirector>
    <officerTitle>Chief Executive Officer</officerTitle>
  </reportingOwnerRelationship>
</reportingOwner>
```

The relationship flags are written as `1` by older filings and as `true` by newer ones
(Apple's 2026 Form 3 for its new CEO) — read both, or the newest insiders vanish.

#### A title can name several offices

"Chairman and CEO" is two seats of one person. `named_offices` (`officer_title.py`) reads
the title word by word and gives every office of the company it names: chairman, vice
chairman, president, general counsel, and the chief executive, financial, operating and
technology officers, in the short forms filers use as well ("Exec. Chairman, Pres, & CEO").

- **Each office is a seat** (`seats`), with its own start and its own claim. The holding
  is written once.
- **An office limited to a part of the company is not the company's.** "President,
  Automotive", "KFC Division CEO" and "Interim CEO" stand as filed.
- **A title that names none of them stands as filed**: "Chief Accounting Officer".

Why (findings item 468): until 2026-12-29 the reader looked for one office after the other
and took the first it found. "President & CEO" was the president, "Vice Chairman & CFO"
the chairman, and the president of a division the president of the company. At 45
companies on dev the filings named a chief executive the reader had passed over; 29 of
them, T. Rowe Price and Lennar among them, had none from any other source.

#### The title box can say "See Remarks"

That is EDGAR's own pointer to the filing-level `<remarks>` element, where the filer
wrote the title (Berkshire's 2026 Form 4s: `<officerTitle>See Remarks</officerTitle>` …
`<remarks>Senior Vice President and Chief Financial Officer</remarks>`).

- The remarks are read like a title box **only when they read as a title** — short, no
  sentence (`_title_in_remarks`, `_looks_like_title`). "Reporting Person is …" before it
  and the list of exhibits behind it are no part of the title.
- Where they name no office of the company the role is a plain "Officer": never the
  placeholder, never the paragraph, and never a role mined out of a sentence, because the
  sentence can describe a post at another company.

The case: Televisa's Form 4 says "Mr. Valim is the Chief Executive Officer of izzi,
Grupo Televisa, S.A.B.'s cable company, and on that basis he may be considered an
officer of Grupo Televisa" — an officer of Televisa, the CEO of its subsidiary.

Why: until 2026-10-25 the pointer itself reached the graph as a role on five dev seats,
in two spellings.

#### A title can go on in the remarks

The title box holds 30 characters. Chubb ends a longer title in a star and goes on behind
the same star in the remarks (findings item 425): "Executive Vice President and*" and
"*Chief Financial Officer".

- The two halves are read as one title.
- Where it names no office of the company, the role is the box's words alone, without the
  star: "*and Executive Chairman, North America Insurance" is a division's office.
- An "and", "&" or comma a title ends in goes in any filing ("Senior VP, Marketing &").

Why: until 2026-12-29 Chubb's CFO and its General Counsel both stood as "Executive Vice
President and*". Of 8,853 titles in the filings read for dev, 49 end in a star, all of them
Chubb's (once ACE's); 9 more stop at an "and" or a comma.

#### The owner's name

EDGAR's record names a person surname first ("Cook Timothy D", "Umpleby III Donald J").
The reader shows the owner as the form and the record write them
(`sec_insiders._owner_name_and_basis`, findings items 186 and 195), by the functions the 13D/G
reader uses.

**1. The form's own signature, where it names the owner**
(`sec_13dg_text.signed_names` + `spelled_by_document`).

- "/s/ Rose Z. Pierson, Attorney-in-Fact for Donald J. Umpleby III" gives "Donald J.
  Umpleby III" — the same full words as the record, initials that do not contradict.
- An attorney's own name is nobody's spelling but the attorney's.
- The mark goes, however it was typed: "/s/", "s/ Samuel H. Altman" (on Oklo's 13D it became
  part of the name; findings item 348), "/s Name", `\s\`. One pattern for this line and for
  the signature field of a structured 13D/G (`without_signature_mark`).
- A footnote's mark goes too (`names.without_footnote_marks`, findings item 416). 21 of
  Toyota's Forms 3 are signed "… as attorney-in-fact for Gill Andrews Pratt (1)", where the
  first remark explains the power of attorney. The "(1)" was the end of two names on dev.
- A signature that repeats the record word for word says the record is in spoken order
  already ("Sandeep Reddy" — turned, it was "Reddy Sandeep").
- Unless that line is wholly in capitals: "/s/ HUANG CHARLES" under the record HUANG
  CHARLES is the record copied, and says nothing about the order — the record is turned
  ("Charles Huang", findings item 233). Six owners on dev sign in the record's order:
  four through an attorney's properly typed "for Sandeep Reddy", all in spoken order,
  and these two in capitals, both surname first.
- One with a comma after its first word ("Sharps, Robert W.") is surname first and is
  turned.

**A signature that shortens or misspells a word still gives the order**
(`sec_13dg_text.ordered_by_document`, findings item 234).

- Step 1 wants the same full words. "Maria Fernanda Nazareth T. de Souza Maia" for the
  record "de Souza Maia Maria Fernanda Nazareth Teixeira" has an initial for one, and
  "Simone Galvao De Oliveira" for "Galvao de Oliviera Simone" spells one otherwise.
- Such a signature gives the ORDER; the words stay the record's: "Maria Fernanda
  Nazareth Teixeira de Souza Maia", "Simone Galvao de Oliviera".
- Every word of the signature must be exactly one of the record's — the same word, its
  initial, or (once, in a word of five letters or more) one typing slip away. Two words
  must be the same outright, and an initial that fits two of the record's words settles
  nothing.
- Why it matters: the record cannot say where a surname of several words ends. Step 2
  cuts it after one word, and against the signatures of dev's owners that is right for
  673 of 675 two-word records, 98 of 121 three-word and 10 of 30 four-word.

**2. Else EDGAR's record, its words moved and never respelt**
(`sec_lookup.person_record_name`).

- The surname goes last, a suffix after it wherever the record set it; a state tag
  ("/NY") is dropped.
- Only a record wholly in capitals is brought to ordinary casing, per run of letters
  ("O'BRIEN" → "O'Brien", "III" kept).
- That is done by a person's rule (`sec_lookup.person_display_name`), not the company's
  `holder_display_name`, which keeps a legal form's initials and every roman numeral and
  made "Jinping XI", "NA Li" and "VI Nguyen" (findings item 223).
- Form D's related persons, typed in capitals as most are, use the same rule (item 221).
- **A record that writes its surname in capitals says where the surname ends**
  ("GARCIA NARANJO ALVAREZ Guillermo", "FERGUSON Lewis H"; `_capital_surname_run`,
  findings item 232). The leading capital words are the surname, however many; they go
  last, in ordinary casing: "Guillermo Garcia Naranjo Alvarez". Filers outside the
  United States type their record this way — 15 on dev, and each of the 12 who sign
  their own form signs with exactly those words as the surname. A record wholly in
  capitals marks nothing and is turned as before. The 13D/G reader names a filer by
  the same function.
- Why not capitalise every word: that made "Kevin Gregory Mcallister", "Amie Thuener
  O'toole", "Irene Yun-lien Lee" and "James W Iii Hunt" — 122 of dev's 1,760 SEC
  persons.

**"Mc" gets its capital back.** A capitals-only record gets its "Mc" capital back
("MCCARTHY" → "McCarthy", `names.restore_mc`, findings item 222): every source that
writes names properly writes "McX". "Mac" is left alone ("Mackenzie" and "MacGregor"
both exist). The rule sits in the person casing itself
(`sec_lookup.person_display_name`), so a Form D person and a 13D/G person typed in
capitals get it too.

**Left as they are:** a record in spoken order whose form only the attorney signs
("Daniel K Weiss" → "K Weiss Daniel", item 195), a surname of several words on a form
only the attorney signs ("Von Hauske Solis Oscar" → "Solis Oscar Von Hauske", "Silva de
Sousa Oliveira Manuel Lino"; item 234): nothing on the form says where it ends.

The issuer's owner list (`sec_roster`) has no signature and uses step 2 alone.

**Several forms, one name** (findings item 238). A person files at more than one
company, and the forms need not agree: Rachel de Oliveira Maia signs her own Form 3 at
Petrobras, an attorney signs the one at Vale. The reader therefore hands on, with the
name, how it was got — `document` (the signature spells the owner), `order` (it gives
the order of the record's words), `record` (the record alone, turned) — and the
person's writer keeps the best grounded of all it sees (`app/best_name.py`,
stored as `Person.name_basis`); the other spelling becomes an alias. Two names on equal
grounds are settled by a fixed order (the longer, then the later in code-point order):
not a judgement, only so that the scrape order never decides. Until then the first
form read named the person for good — "Maia Rachel de Oliveira", because Vale stands
before Petrobras in the target list. The 13D/G reader's names are graded the same way,
the filer's (`sec_13dg._shown_name_and_basis`) and the co-filers', with a grade of their
own between the record and its order: `typed`
([How a party's name was got](13dg.md#reading-a-reporting-persons-block-the-traps),
findings item 399). The merge of two entries asks the same rule
([Merging](../deduplication.md#merging--post-personsmerge)). A person with a Wikidata item
keeps the item's label, another register's person the register's name.

#### A person's only — a company is kept as filed

A name with a legal-entity suffix is kept as filed.

- The runner never gives a company a Person node or a seat.
- A reporting owner whose CIK an Entity already holds is that company, whatever the name
  looks like; its holding is written from that Entity, found by the CIK.
- Where the one legal form is the first word, it can be a surname: "BANK JANE M". Then EDGAR's
  record of the owner decides
  ([A person or a company](cik.md#a-person-or-a-company-what-the-filers-record-says), findings item
  381), and the reader hands its answer to the runner (`is_company`), since the name shown, "Jane M.
  Bank", would be asked about again.

Why: Embraer files Form 4s as a director of Eve Holding. Turned around, "EMBRAER S.A."
became "S.a Embraer", lost the suffix that tells the runner it is a company, and was
minted a Person with Embraer's CIK and a Director seat (findings item 21, 2026-10-31).

### Which insiders — the last 15 months

What the code does:

- Insiders are listed from every Form 3, 4 **and 5** (`INSIDER_FORMS`) filed in the **15
  months** before the issuer's newest one (`FORM4_WINDOW_DAYS = 456`).
- Newest first, one per reporting person — up to `MAX_FORM4_FETCH = 60` people.
- The window is read whole. When EDGAR's inline index (the newest ~1,000 filings) ends
  inside it — JPMorgan's on 2025-11-10, its window from 2025-07-16 — the next
  submissions page is read for the rest, and the seat dating (see *When a seat began*)
  reuses that page.
- `MAX_FORM4_SCAN = 1000` documents is only a runaway guard and logs a warning when it
  binds.

Over the 136 SEC filers of the scrape list the window is 4,975 documents (median 15,
Alphabet 226; TSMC 333 on 2026-11-11), read once — Archives documents are cached.

#### Why Form 5 too

Form 5 is the annual statement of what needed no Form 4 — gifts, small acquisitions — in
the same XML. A director who only ever files that was not listed until the window read
it (WesBanco's Michael J Crawford, Form 5 of 2026-02-10; findings item 119).

#### Why the scan guard is 1,000

At 300 it was a rule: TSMC filed 333 Form 3/4s in eight months, and when 30 new Form 4s
arrived on 2026-11-10 its seven directors — National Development Fund among them, each
with one Form 3 of 2026-03-18 — fell past the 300th document and left the graph
(findings item 105).

#### Why a window and not a document count

It used to be the newest **50 documents**, and a few officers filing often used them up
(findings item 9, 2026-10-31):

- Bank of America listed 8 of its 29 insiders, none of the nine directors of its
  2026-05-06 grant (Clayton Rose among them) nor its CFO;
- PBF Energy lost the five directors who filed on 2026-04-30, at documents 51–55.

Which board a rebuild wrote depended on the officers' trading that month.

#### Who the window misses

Most sitting directors file at least once a year (the annual grant), so the window holds
most of the board; someone whose last filing is older is not listed here.

Not every board grants yearly: Robyn Denholm, Tesla's chair, last filed on 2025-05-08
and Meryl Witmer, a Berkshire director, on 2025-03-04 — both outside the window. They
get their seats from the proxy's roster (the section after this one), and their holdings
from the person-centric pass below it.

### A board without grants — the proxy's roster (`sec_roster.py`, findings item 115)

The window rests on "every sitting director files at least once a year". A board that
gets no stock grants does not: Berkshire Hathaway's window held 2 of its 13 directors
(Kenneth Chenault's only filing is his Form 3 of 2020, Stephen Burke's of 2009), Tesla's
3.

Two things EDGAR has say who sits on the board, and neither does alone:

| Source | What it gives | What it lacks |
|---|---|---|
| **The proxy's ownership table** (the newest DEF 14A, the company's own DEFC14A, or 10-K/A that carries the table — `proxy_statement.latest_table`) | every director, nominee and named executive officer as of its record date | by name only |
| **The issuer's reporting owners** (`cgi-bin/own-disp?action=getissuer&CIK=…`, one request; `issuer_owners`) | everyone who ever filed a Form 3/4/5 about the company, with the person's CIK and a "Type of Owner" (director / officer: title / 10 percent owner) | Berkshire's 23 include Bill Gates, David Gottesman and Thomas Murphy sr., long gone: leaving a board needs no filing |

A person the proxy names **and** the owner list holds as a director who is no officer
gets a Director seat (`roster_insiders`, called by `scrape_company` after
`fetch_executives`, for the people its list lacks). The records have the window's shape,
so the seat writer, the claims and the departures pass take them as they are.

#### The name match is strict

`match_owner` matches the surname and the first name, or:

- a nickname of it ("Joe Gebbia" ~ Gebbia Joseph). The table is `names.NICKNAMES`,
  shared with the duplicate-person scan. A short name of two formal names — "Steve" —
  meets either, so two such owners leave it undecided (findings item 224);
- initials for the given names ("JB Straubel" ~ Straubel Jeffrey B).

Never a surname alone and never a shared first letter.

- Where father and son are both owners (MURPHY THOMAS S and MURPHY THOMAS S JR) only a
  suffix the proxy states decides.
- A middle initial tells Susan A. Buffett from BUFFETT SUSAN T.
- Two candidates left → no seat.

Whether the window already lists the person is asked generously (`has_seat`: the surname
and one shared initial) and then by CIK, so nobody is written twice.

#### The start

The start is the person's own newest Form 3 about the issuer (`own_form3`: their
submissions, Form 3s only, up to `MAX_PERSON_FORM3 = 25` — one per company they ever
joined, where their Form 4s about other companies would bury it).

- Its date is the seat's `since` and the filing its source.
- It also decides the role where it is the person's own: JB Straubel is "officer: Chief
  Technology Officer" in the owner list (2010) and a director by his Form 3 of 2023.
- A joint Form 3 (a fund and its director) only dates the seat.
- Without a Form 3 — Howard Buffett, a director since 1993 — the seat has no start and
  the proxy is its source.
- The owner list's date column is not used: it is neither the first nor the newest
  filing.

#### Only where silence is the rule

At a board that grants shares every year, a director who is in the proxy and not in the
window has usually **left** — at the very meeting the proxy was written for. Pool's 2026
proxy names Carlos Sabater: his last grant is of May 2025, every other director filed
one in May 2026. The first version of this reader gave 33 seats on dev, and 13 were such
people (ONEOK's two, Valvoline's, Herc's, HubSpot's …).

So a seat is given in three cases only.

**On a quiet board** — the window lacks at least as many of the proxy's outside
directors as it holds (`seated_directors`): Berkshire lacks 8 and holds 1, Tesla 5 and
3.

**To a director who has filed nothing since their Form 3** about the issuer, about any
company (`silent_since`, read off their own index): no grants to file for — a
shareholder's nominee, as Eve's Luis Carlos Affonso (Embraer) or LifeStance's Katherine
Wood.

**To a director who did file inside the window, jointly** (`filed_jointly`, findings
item 118).

- The window lists a filing under its first reporting owner, and a director who reports
  together with the fund they sit for is a later one — Innovex's Jason Turowsky, last of
  the reporting owners of the Form 4 of 2026-08-10 that Amberjack Capital Partners
  leads. The window credited the fund, so he looked like a director who had stopped
  filing.
- The person's own Form 4/5s since the window's start are opened (at most
  `MAX_PERSON_LATER = 8`) for one about the issuer in which their own block is flagged a
  director.
- The flag alone is no proof — a joint filing copies it to every filer, and 31 of the 33
  later owners so flagged in the windows of dev's issuers are the funds' own entities —
  so the proxy's name stays the condition: only a person the proxy names is asked about.

Everybody else stays out: a director who filed yearly and then stopped is more likely
gone than quiet, and an open seat for somebody who left is the worse error.

#### Outside directors only

The table also lists last year's named executive officers, and those include the
departed: Molson Coors' 2026 proxy names Gavin Hattersley, who retired as chief
executive in 2025 — and a departed officer files nothing more, so he looks exactly like
a director without grants. An officer who serves files for the yearly grant and is in
the window.

#### No holding

No holding is written from a roster record: a Form 3's count is as old as the seat. The
person-centric pass below asks each seat holder's own Form 4s as for anybody else.

#### Not found, and measured

Not found:

- a person EDGAR lists under no matching name (Tesla's "Tom Zhu" is Zhu Xiaotong — in
  the window anyway) or not at all (Wallace Weitz files nothing under Berkshire);
- a director who is not standing again is listed until the next proxy.

Measured on dev (2026-11-14, read-only): 86 companies with SEC seats, 66 with a table;
16 seats at 5 companies — Berkshire 8 (6 → 14 insiders), Tesla 5, Eve, LifeStance and
Symbotic 1 each; 218 requests for the 26 companies that had anybody to look up.

Left for other findings: a director named only as the second reporting owner of a joint
Form 4 (Innovex) and one who files Form 5 instead of Form 4 (WesBanco) are in neither
list.

### People the window misses — the person-centric pass

After the issuer-side scan, every person who holds an **open seat** at the company (from
Wikidata or an earlier scrape) and has no ownership edge to it is looked up by their own
filings (`runner_sec._seat_holders_pass`, `fetch_insider_holding`).

#### Who is asked, and in which order

Each person once, up to `MAX_INSIDER_LOOKUPS = 15` per pass, **in turn**: those never
asked first, then those asked longest ago, by id within a tie
(`runner_sec._seats_to_ask`; the time of the ask is `form4_asked_at` on the person's
open seats at the company, `_mark_seat_asked`).

Why (findings item 154): in id order alone, a person asked with nothing found — no Form
4 of their own, as most directors a knowledge base names — kept the slot on every run.
At a company with more than fifteen such seats whoever sorted behind them was never
asked: 11 of the 54 passes of the 2026-11-23 rebuild asked exactly fifteen, Bank of
America's and Morgan Stanley's among them. The requests per pass are the same; a
run-all's second pass now asks the next fifteen.

#### Only the living are asked

A founder's role stays open after the death (`roles.end_seats_at_death`), and the newest
Form 4 of a dead person is not what they hold.

Why (findings item 149): Steve Jobs († 2011) got his Form 4 of 2007 as an open Apple
stake once the bulk name list resolved his name, and 31 dead founders (Henri Nestlé,
Henry Wells …) were searched on EDGAR at every scrape.

#### When the pass runs

The pass — these lookups and the 8-K departures (see *When a seat ended*) — runs at the
end of the SEC scrape and **once more at the end of a run-all** when a later source
added seat holders without a holding (`runner_sec.seat_rerun_target` →
`run_sec_seat_holders`, the issuer's share count from the cached XBRL fetch; the result
carries `seats_rerun`, the on-demand run log a row with reason `new_seats`).

Why (findings item 67): the registers run before the knowledge bases (findings item 60),
so on the SEC's own run Wikidata's officers are not there yet. In the 2026-11-06 rebuild
22 of them kept their CIK but lost their item id, five lost their Form 4 holding and
their CIK, and the big filers' run-all totals fell by exactly those persons.

**The rerun reads the filer's seats under the id the node has when it asks**
(`runner_sec.seat_rerun_target`, `_node_id_now`). The SEC run writes a filer that GLEIF
never loaded as `sec:{CIK}`, Wikidata then states its LEI and the node is renamed
`lei:{LEI}` with a forwarding row. The old id answered "no seats", and BofA, NYT, Wells
Fargo and Morgan Stanley never got the second pass (rebuild 2026-11-07b, findings item
67 b).

#### Finding the person on EDGAR

A person who already holds a CIK is asked by it. Otherwise the name is searched in
EDGAR's filer index. That search matches from the start of EDGAR's own spelling, which
is **surname first** ("DENHOLM ROBYN M"): "Robyn Denholm" finds nobody, "Denholm Robyn"
finds her.

- `_lookup_person_ciks` asks surname first (given name, surname; a middle name and
  Jr./Sr./III left out), then the name as given (an SEC-styled name already is surname
  first).
- A search with one match names the filer, which is kept only when it has the given name
  and the surname.
- A search with several gives CIKs alone, up to `MAX_PERSON_CANDIDATES = 5`, and each
  candidate is tried in turn: their newest `MAX_PERSON_FORM4 = 20` Form 4s are opened
  until one names the company as issuer (`issuerCik`), which is what tells namesakes
  apart.

Why (findings item 29): until 2026-11-01 the search asked with the name as stored, so
this pass never found anyone whose name came from Wikidata. The 50-document cap had
hidden that, and the 15-month window showed it: Denholm and Witmer lost their CIKs and
holdings in the rebuild of 2026-10-31b.

#### What is written, and on whom

- The holding found is written as a Form 4 holding.
- The CIK it was filed under is given to the person when no other vertex holds it (one
  CIK, one party) — which keys them `sec:` (`node_ids`, a CIK outranks a QID), the old
  id forwarding.
- When another **person** already holds that CIK, the holding is theirs — the Form 4's
  own reporting owner — and the 13D/G check and the write go to that node, not to the
  seat holder that asked (`runner_sec._holder_of_found_cik`); the two are left to the
  person dedup.
- A CIK a **company** holds is not this person's filing: nothing is written.

Why (findings item 73): before 2026-11-07 the seat holder took the holding. The check
asked the Wikidata twin, which held no 13G while the person's EDGAR node did, so
Galperin, Gracias and Tsai each got a Form 4 edge beside their 13G, and the merge kept
the Form 4 (the merge side is `owns_merge.statement_rank`).

### When a seat began — Form 3

A Form 4 dates a **trade**; it says nothing about when the person took the seat. So the
SEC role edges carried no start date at all (204 on dev, none dated by SEC itself — the
few that had one had borrowed it from Wikidata).

A **Form 3** is filed within ten days of becoming an insider and its `periodOfReport` is
the appointment date to the day: John Ternus's Form 3 says 2026-09-01, Apple's stated
transition date; Jennifer Newstead's 2026-03-01.

What the code does:

- `fetch_executives` keeps reading **Form 3s past the insider cap** (they are a few a
  year; `MAX_FORM3_SCAN`) and attaches `since` to **each seat of the listed person that
  the Form 3 names as well** (`_date_seats`, by `canonical_role`). A president who became
  chief executive later has two seats and may have a start for one of them only.
- A Form 3 for a different seat — VP then, CEO now — dates the wrong thing and is left
  alone.

#### The older index pages

The inline submissions index holds only the newest ~1,000 filings (Microsoft: back to
August 2020). So while a listed person's seat is still undated the **older index pages**
(`filings.files`; Microsoft has two, 2008–2020 and 1994–2008, with 58 Form 3s) are read
too — at most `MAX_OLDER_PAGES` pages and `MAX_OLDER_FORM3` documents, Form 3 entries
only (`_date_from_older_pages`). Index pages are never cached; the Form 3 documents are.

- That dated Amy Hood (CFO, 2013-05-08) and Alice Jolla (2020-07-31).
- Kathleen Hogan's Form 3 is for a different seat, and Brad Smith's appointment (2002)
  predates electronic Form 3s (mid-2003) — nothing in EDGAR dates those, only Wikidata
  can.

#### A date the whole board shares is the issuer's event

A Form 3 dates the day the person became **subject to Section 16**, which is their
appointment only when the company already was. When the company itself becomes subject —
a listing, a lost foreign-private-issuer status — every sitting officer and director
files a Form 3 on the same day: Embraer's whole board came out as "since 2026-03-18".

A Form 3 date shared by `FORM3_CLUSTER` (3) or more people is the issuer's event, not a
seat, and is dropped (`_drop_issuer_event_dates`).

### When a seat ended — "Former …" Form 4s and 8-K Item 5.02

A departing insider files nothing, so the roles list only ever grew: every executive who
had ever filed a Form 4 in the index window stayed "current". Three statements of a
departure exist on EDGAR, and each closes the seat (`_close_role_sec`, `until` on the
edge, a claim beside it). A founder's role is no seat and stays open.

A closed seat is a new spell if reasserted later: Steve Jobs's two CEO tenures are two
edges, which is what the timeline exists to show. "Later" is the day the form is about
(`held_on`), not the day it was filed: whoever leaves files their last Form 4 days after
that day. AuthenTec's F. Scott Moody left with the takeover of 2012-10-04 and filed on the
9th. Dated by the filing it was a return, which the 8-K ended again, one more ended row at
every scrape (until 2026-12-30).

#### A Form 4 whose relationship is "Other: Former Chief Financial Officer"

- The insider's newest filing says the seat ended; `periodOfReport` dates it. Rare, but
  structured and exact. "Former President and CEO" ends both.
- Where there is no seat to close — a database built after the departure — the seat is
  written CLOSED: the person's own filing states the position and its end, their Form 3
  (inline or on an older page) its start.

Why (findings item 74, the user's option (a)): until 2026-11-07 a departure only closed
a seat already on the graph ("never mint someone to close"). Verra Mobility's CFO Craig
Conti, whose "Former Chief Financial Officer" Form 4 came a day before that night's
rebuild, was in the database before with a closed seat and absent from the new one.

An 8-K stays narrative: it still closes only seats it finds.

#### The box "no longer subject to Section 16"

Forms 4 and 5 have a box for whoever is no insider of the company any more, neither a
director nor an officer. The rest of the form looks like any other and still says
"Director" (`left`, `_end_seats_left`).

- **A director's seat ends.** Any other seat of the person's at the company ends with it.
- **An officer's seat ends where the company goes on without them**: one of its insiders
  reports about a day more than `GOES_ON_DAYS` (30) later. At a takeover the whole
  management ticks the box, because the shares are gone, and may stay in office: Jeff
  Weiner led LinkedIn until June 2020, three and a half years after Microsoft bought it.
- **The day is that of the last trade the form reports.** The form's own day is that of
  the first, and a form may bring a late one: Reid Hoffman's last about LinkedIn is dated
  by a trade of August 2016 and reports the shares paid out on 2016-12-08 as well.
- **The newest form decides**, as it does for the title. Six of the 168 insiders who had
  ticked the box in the filings read so far filed again without it.
- What the person held on that day is written like any insider's holding.

Why (findings item 472): the box was not read until 2026-12-29. Forty people on dev were
listed as sitting who had left, NV Energy's board of 2013 and the three directors
Microsoft's annual meeting of 2026-12-10 did not elect again among them. Alphabet's
chief accounting officer, Better Home's chief operating officer and GitLab's chief
accounting officer had ticked it in the days after the 8-K that announced their leaving.

#### Form 8-K, Item 5.02

"Departure of Directors or Certain Officers …", which a company must file within four
business days.

- The submissions index carries an `items` field per filing, so the 8-Ks that carry Item
  5.02 are known **without opening any document**; the newest `MAX_8K_FETCH` are read
  (Archives files — cached forever).
- The item text is running text — the closing claim is graded `narrative`, the weakest
  reading there is — so it is read **only for names we already list** (this scan plus
  the people already on the graph) and never to mint anyone.
- An announcement names more people than the one who leaves. So each word that says a seat
  ends is asked whom it is about, when, and what of (`who_leaves.leavers`).

**Whom.** "Resigned", "will retire" and "Ms. Doe's departure" are about who stands before;
"the resignation of", "succeeds" and "a transition of duties from" about who stands after.
"Mr. Gary will succeed Michael Bless, who will step down" ends the seat of Bless alone.

- Names in one breath leave together: "Eve Howard and Deneen Howell resigned". In "the
  Company terminated Drew Buckley, Chief Executive Officer, … and Kelly Goodman, General
  Counsel" each loses the office named with them.
- A person is named by the surname with a first name of theirs or a short form of it (Bob
  Iger), or with an honorific where the item names nobody else of that surname. A bare
  surname never matches, and "Thomas S. Murphy" is not the "Jr." on the same list. Capitals
  inside the surname do not matter: the index of EDGAR's filers has "Demuro" for the "DeMuro"
  of the filing.
- It is nobody's departure when the word describes somebody ("the retired chairman of
  BASF"), names the end of a term ("until her earlier resignation or removal"), a condition
  ("if Ms. Roe resigns"), an agreement that ends, a seat on a committee, or another company
  or an earlier year ("retired from Walmart Inc.").

**When.** The day that belongs to the word: the effective one before the one it was said on,
the nearer one where a sentence has two. "Effective as of the Transition Date" is the day the
item has given that name. A successor's first day ends the seat of who is succeeded. What
has happened ("resigned", "passed away") on no day of its own takes the sentence's, else the
day the 8-K reports.

**What.** The seats the words behind it name, in the graph's terms:

| The item says | What ends (`sec_writer._ends_with`) |
|---|---|
| an office: "as Chief Financial Officer" | the seat of that office, "SVP, GC and Secretary" for the general counsel among them; the others stay |
| the board: "as a director", "not to stand for re-election" | the directorship; the chair only where it is named |
| a task the graph has no office for: "Head of Global Distribution" | every seat that names no office of the company, not the directorship |
| the company, the employment, a mere rank, or nothing: "will retire" | every seat |
| … and "will continue to serve as a director" in another sentence | every seat but those on the board |

What the person becomes or stays is not left: "from Chief Executive Officer to Executive
Chairman", "and retains the position of Chairman", "but not as a director".

An item says it more than once: a day given as that of the change beats the day of the
announcement, and the earliest such day a later one.

**A later report holds the seat.** Prose keeps its surprises. Who has left files no more
insider forms; who changed the post states the new one there. So a seat that cites a Form
3, 4 or 5 about a day after the end that was read stays open (`later`, from the days in the
submissions index). A proxy does not count: its table lists last year's officers as well.

**Why** (findings item 471): until 2026-12-29 everybody named in a sentence with a word like
"resign" was taken to leave, on the sentence's day. Of the 58 SEC seats an 8-K had ended on
dev 33 were still held: Jesse Gary, appointed chief executive of Century Aluminum, lost the
seat there on the day the predecessor stepped down, and Vicki Hollub was no longer a director
of Occidental. The reader was built on the 713 items read until then; the sentences behind
its rules, most of them word for word from those filings, stand in
`tests/scraper/test_who_leaves.py`.

**A day that lies ahead is an announcement.** HubSpot's 8-K of December 2026 says that its
CFO leaves on 2027-02-11. The seat carries that day at once and stays among the company's
current ones until then ([In force today](../data-model.md#in-force-today)).

- A newer 8-K moves the day, sooner or later. The 8-Ks are read newest first, in every run,
  so each departure is handed on with the links of the filings that came after it and its
  own (`newer`): a day one of those announced stays (`sec_writer._close_role_sec`).
- A day that has passed is no longer moved.

**A forward-looking notice with no effective date is not closed.** Reid Hoffman's
"decided not to stand for re-election at the annual meeting" leaves him serving until a
meeting whose date the text does not give.

**The statutory heading is stripped.** The item's heading ("Departure of Directors or
Certain Officers; Election of Directors; …") is stripped before reading and a lettered
paragraph ("b) On May 4, 2025 …") starts its own sentence. Why: until 2026-10-25 the
heading stayed glued to paragraph b) of Berkshire's May-2025 8-K, its word "Departure"
made that paragraph a departure, and Greg Abel — named in it as the *appointed* CEO —
was closed on the day his seat began.

#### Item 5.02 read a second time, by a model (`departure_reader.py`)

The rules above never end. When they were finished, about a dozen real departures in the 713
items were still unread, each worded its own way: "the effective date of his retirement will be
December 31, 2022", "step away as", "removed from the Board without cause each of …". No further
wording goes into `who_leaves`. An item may be read by a language model as well, and where the
two readings differ about a person the model's counts.

An item nobody asked about is read as before. So is every item when there is no key, no bucket,
or an answer that cannot be read.

**The model copies, code decides.** It gets the company's name, the day the report is about and
the item's text. It answers with an entry for everybody who leaves and each day on which they
give something up: the name, the posts, the posts they keep, the day, the passage that says it,
all copied word for word, and whether they leave the company itself. Everybody else with a post
there it lists separately. Which seats the posts are and which date the day is, code says, by the
rules it has for its own reading.

**What is checked** (`_refused`). An entry counts only when:

- everything it copied stands in the text, compared without spaces, since some filings have them
  inside their words ("On Ju ly 31 , 2023, the Board");
- the passage names the person;
- something is given up: a post, or the company;
- the day is one day, between 400 days before the report and 1,100 after it. A day without its
  year has to lie within 45 days of the report, which then says the year;
- who leaves the company keeps no office there. A seat on the board they may keep.

**Two readings made one** (`second_reading`), person by person:

| The model | What counts |
|---|---|
| does not mention the person | our own reading |
| has an entry about them that fails a check | our own reading |
| names a day | the model's seats and days, marked; one our own reading has too stays unmarked |
| says that they go, and that the text gives no day yet | no seat ends |
| lists them among those who stay | no seat ends |

What has happened without a day in the text happened on the day of the report, in both readings.
A month alone is no day.

**Two posts the graph has no name for.** Who gives up one and goes on in another ("Chief
Accounting Officer and Controller", now "Vice President, Treasurer and Tax") leaves some of their
seats and keeps the rest. The seats are called what a Form 4's thirty characters say, so
`officer_title.gives_up` compares the jobs, not the titles: a seat ends when every job it names
is one of the post's and one at least is not kept.

- "Interim Chief Financial Officer" is the seat "Interim CFO", a "Corp. Controller" a controller.
- The rank beside a job says nothing: "SVP, Chief Accounting Officer" ends as well. It counts for
  a seat that has nothing else ("EVP").
- A word that limits a job stays with it. Who gives up "President, Automotive" is still "President".

**Whose chair it is.** "Executive Chairman of the Board of Directors" is one post, the chair. Who
gives it up and goes on as "non-executive Chairman of the Board" or as lead director does not leave
the board: LifeStance's Kenneth Burdick on 2026-03-16. Where they keep nothing on the board, the
same words end both seats, as before.

**What it cannot do.** It adds no person and no seat: an entry about somebody the graph does not
list is nobody's. It asks for no rule of its own to end a seat: the days go the way of our own
reading's (`sec_writer._close_role_sec`), and a later insider form holds a seat against both.

**Who read it.** The seat's claim names the model beside the day (`until_read_by_model`), the
grade stays `narrative`, and the profile hands it on with the seat. So the page can say it.

**Asked by hand, in batches.** Only `manage.py departure-reader` asks (`departure_reader_ask.py`),
never a scrape and never a rebuild.

- It goes over the companies with a seat in the graph, those ended included: a rebuild has every
  seat open until it reads the announcement again.
- It takes the 8-Ks a scrape reads, the `MAX_8K_FETCH` newest, and asks about each that names
  somebody we list and that this model has not answered yet: 539 of 713 on dev.
- An item that says how somebody's health is stays here (`tells_of_health`): "his resignation from
  the Board, effective immediately, due to health reasons", one of the 713. The command names it,
  and our own reading of it counts.
- The newest of every company goes first, so a trial run (`--limit 100`) sees many companies.
- The answers lie in the bucket, `footnotes/departures/{cik}/{accession}.json`, with the text as
  it was sent. The checks run anew at every reading, so a better check needs no new question.
- How answers are kept, batches sent and fetched again after a run broke off, and what a run may
  spend is the same as for the ownership tables ([proxy.md](proxy.md#asked-by-hand-in-batches)).

An answer reaches the graph with the next SEC scrape of the company. A scrape ends seats, and
moves an end that still lies ahead; it opens none and moves no day that has passed. So where our
own reading was wrong before the model was asked, the rebuild puts it right.

What is sent is part of a public filing. It names officers and directors, and now and then says
why somebody goes: an illness, a death. Anthropic is a processor (record of processing,
pamten-legal).

#### Which record said so

Every seat claim names its filing in `filing_type`, as the ownership claims always did:

| `filing_type` | For |
|---|---|
| "Form 3" | an initial statement |
| "Form 4" | any later one (`sec_writer.form_label` reads the document type) |
| "Form D" | a private company's officers and directors |
| "8-K" | an Item 5.02 departure |

So the Sources panel reads "SEC EDGAR · Form 4" beside a seat as beside a holding.
Claims written before 2026-10-25 carry no filing type; the next scrape of the company
rewrites them.

**Ownership claims are keyed by the filing's family** (`claims.filing_family`: Form
3/4/5, Schedule 13D/G, 13F, Exhibit 21, EX-8.1, the acquirer's XBRL). So a Form 4 and a
13G about one pair are two claims and two panel lines — the register made two statements
— while an amendment updates its family's claim (2026-10-26; see *Claims* in
docs/data-model.md).

**A departure is recorded on the same claim as the appointment** (one claim per source
and position).

- The claim keeps the appointment's `filing_type`, `source_url` and `read_from` and
  gains the departure's `until_source_url`, `until_read_from` and, where a model read it,
  `until_read_by_model` (`claims.close_role_claim`).
- The seat edge likewise keeps its own citation and cites the closing filing in
  `until_source_url`. A form that states the end itself is its own closing filing, also on a
  seat written closed.
- A later Form 4 re-read of the closed seat brings no end and the same start, and leaves
  the end alone (`claims._END_KEPT`) — it used to write "open" over the 8-K's departure.
- A seat of someone since dead is closed on the death date instead, by the graph's own
  rule (`until_reason = death`, see docs/data-model.md).
