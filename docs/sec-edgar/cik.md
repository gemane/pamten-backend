# SEC EDGAR: Finding the company: CIK and former names

Part of [the SEC EDGAR scraper notes](../sec_edgar_scraper.md) — the filer number a name resolves to, whether the filer is a person or a company, and the names a filer had before.

- [Finding a Company's CIK](#finding-a-companys-cik)
- [A person or a company: what the filer's record says](#a-person-or-a-company-what-the-filers-record-says)
- [Former names → aliases](#former-names--aliases)

---

## Finding a Company's CIK

Every EDGAR entity has a Central Index Key (CIK) — a zero-padded 10-digit integer.
It is required to locate filings.

**Step 0 — the CIK the database already holds (2026-10-27):**
Before any search, the runner resolves the query to its node with the same
credible-match resolver the Exhibit 21, acquisitions and 13F passes use
(`runner_sec._stored_entity` → `resolve_best_entity`). When that node carries a
`sec_cik` (from an earlier scrape, a Wikidata identifier or a GLEIF/SEC merge),
the filer is read by that number (`sec_filer.company_by_cik`, the submissions
document) and no name has to match. The name search below runs only for a
company the database holds no CIK for, or one whose stored CIK EDGAR does not
know (404). Why: the name search finds only what its indexes list. "SpaceX" is a
trade name (EDGAR: SPACE EXPLORATION TECHNOLOGIES CORP, neither equal nor a
prefix), and Nestlé files no 10-K or 20-F, so neither was found while both nodes
held the right CIK. By number, SpaceX reads its 13D/G holders and ten officers.
Nestlé is found but yields no edges: its one large-holder filing (2024) is
pre-XML HTML and its Forms 3/4 name it as the owner, not the issuer.

A query written with its legal form is a whole legal name (findings item 104,
2026-11-11): the resolver takes a node for it only when one of the node's names
holds the query's words, in any order and no other, and ends in the same form
(or a name of the node states no form at all). The 2026-11-10 rebuild ran
"Citadel Securities Llc" before the LLC's own node existed — Tesla's joint 13G/A
now goes to the GP alone (item 93) — and the resolver took Citadel Securities GP
LLC, every word of the query being in its name; the SEC part then read the GP's
CIK and the LLC's own 13G holdings were never written. Hiding each replay
target's own node on dev showed 35 such fallbacks, every one another company
(Barclays Bank for "BARCLAYS PLC", Tesla LLC for "Tesla, Inc.", an Occidental PAC
for "OCCIDENTAL PETROLEUM CORPORATION"); now none is taken and the name search
runs. A query without its form ("Berkshire", "Citadel Securities") still takes a
longer name. The cost: a conversion no name of the node records reads as another
company — EDGAR's "YouTube Inc" no longer answers "YouTube LLC", as item 87
decided for Exhibit 21 rows.

**Step 0b — the stored node's LEI, confirmed by the filer's own filings (2026-10-27):**
When the node the query resolved to holds an **LEI and no CIK**, the name search
below found a filer, EDGAR states **no LEI** for that filer, and the two names key
alike (`normalize_entity_name`), the runner asks the filer's own filings whether
the LEI is its own (`runner_sec._confirm_stored_lei` → `sec_lei.confirm_filer_lei`). On
a confirmation the scrape writes with that LEI, the upsert resolves the node by it
(`_upsert_entity_by_name` tries CIK, then LEI, then the name), the node gains the
CIK, and `lei_source_url` keeps the filing. Without it the write minted a twin keyed
`sec:{cik}`: after the 2026-10-26 rebuild Unilever was Companies House's
`gb-coh:00041424` (LEI 549300MKFYEKVRWML317, country NL) beside EDGAR's UNILEVER PLC
(CIK 0000217410, GB). The country kept the name match apart, and no hard id joined them.

**A name alone carries no CIK onto a node (2026-10-29).** When the upsert finds
the node by its name (exact, by name key, or by a name prefix) rather than by an
id, the write's CIK goes onto it only if (`graph_writer._not_this_filer`):

- the node carries no other CIK or LEI — before, the `SET` replaced it;
- a node that carries an LEI and no CIK is the filer only when the filer's own filings
  state that LEI (`sec_lei.confirm_filer_lei`, asked first and kept as `lei_source_url`;
  findings item 64) or, failing that, when the registers agree (`legal_identity`);
- EDGAR's **current** name for the CIK is one of the node's names (its name or
  GLEIF's other names), compared on `_name_key`: legal forms, "the", accents,
  punctuation and EDGAR's "/DE/" tags dropped, every other word kept — "The
  Coca-Cola Company" and "COCA COLA CO" agree, "BlackRock" and "BlackRock
  Finance" do not. A filer write with `register_name` holds EDGAR's name
  already; any other write fetches it once per CIK, since the next write finds
  the node by that CIK. When EDGAR cannot say, the name match stands.

Otherwise the write takes a node of its own, keyed `sec:{cik}`. A filing spells
the name its filer had **then**: BlackRock's pre-2024 13G filings say "BlackRock
Inc." under CIK 0001364742 — the old parent, now "BlackRock Finance, Inc." — and
that spelling found GLEIF's node of the 2024 parent "BlackRock, Inc.", which took
the old CIK and then EDGAR's name for it, while the new parent's own filings drew
`sec:0002012383` beside it (2026-10-29 rebuild: 179 and 325 edges; about 112
subsidiaries drawn twice, GLEIF's RR edges on one node and the 10-K's Exhibit 21
on the other). The prefix match failed the same way: "Tencent Music Entertainment
Group" begins with the word "Tencent", and Wikidata's node "Tencent" took Tencent
Music's CIK.

How the check works:

1. One full-text search, `"{LEI}"` filtered to the CIK (`efts …/search-index?q=…&ciks=…`).
   Unilever: 170 hits, all its own 6-K directors'-dealing notices. Apple: none. Not
   every filer states its LEI anywhere, so a miss means **unknown**, never "a
   different company".
2. Up to two hit documents are read (`MAX_DOCUMENTS`; Archives files, so `sec_cache`
   keeps them). Every 20-character code that passes the ISO 17442 check digits
   (mod 97-10) is an LEI; a look-alike string fails the checksum.
3. **The only LEI of a document the filer filed alone** confirms it: Unilever's
   notices ("a) Name Unilever PLC b) LEI 5493…"), Berkshire's and Alphabet's note
   prospectuses ("Issuer Berkshire Hathaway Inc. LEI …").
4. **Among several LEIs, or in a document several filers share**, the filer's name must
   **label** the LEI: the name's words, then only legal-form and label words
   ("LEI", "Legal Entity Identifier", "is", "b)") up to the code, within 300
   characters. Sysco's 424B5 states "Sysco Corporation’s Legal Entity Identifier is
   5RGW…" and "Sysco Holdings’ Legal Entity Identifier is 2549…". "sysco" stands
   before both, but only the first is Sysco Corp's. "Holdings" and "group" count
   as name words here, although the issuer matcher drops them as noise. Fiserv's
   "Issuer Legal Entity Identifier … Guarantor Legal Entity Identifier …" names
   nobody, so it confirms nothing. Kraft Heinz Foods Co's prospectus is filed under
   its own CIK and the guarantor Kraft Heinz Co's alike. It holds one LEI, the
   issuer's, and the shared-filing rule keeps the guarantor from claiming it.

The entity dedup asks the same question for a twin that already exists (see
docs/deduplication.md, "An LEI the filer's own filings confirm").

**Step 1 — tickers file (preferred):**
`company_tickers.json` maps ~10,000 listed companies to their CIK, ticker, and
registered name. It is a flat JSON object keyed by an arbitrary integer index:

```json
{
  "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
  "1": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"},
  ...
}
```

Both the query and the `title` are read as **the name's words and the legal form
it states** (`_name_parts`): EDGAR's tag ("/NEW/") dropped, lowercase, punctuation
gone, and the form words at the END taken off the words and kept as the form, in
one spelling — "Lennar Corporation" and "LENNAR CORP /NEW/" are both (lennar, corp),
"UBS Group AG" is (ubs group, ag), "Nvidia" (nvidia, no form). "Group", "Holding(s)"
and "Companies" are words of the name, not forms (UBS Group AG owns UBS AG);
"Co"/"Company" goes with the tail and is no form, since every kind of company calls
itself one. A registrant **is** the query when the words are the same and its form
is of the **kind** the query states (below), or begins with it ("Bertelsmann SE"
for Bertelsmann SE & Co. KGaA); a query that states no form leaves it open. Among
several such registrants the title as written wins (FIRST BANCORP /NC/ is not
/PR/), then the shortest. A query **without** a
form may also be the first words of a longer name ("Petrobras", "Alibaba Group" for
Alibaba Group Holding Ltd) — whole words, and held to the similarity of 0.55; a
query that states its form is a whole name and is nobody's prefix. Then a title with the **same words in another order**,
held to three words or more (the writers' unordered rule, item 58) and without the
similarity hold — EDGAR conforms a filer named after a person surname first, so the file's
"PRICE T ROWE GROUP INC" is "T. Rowe Price Group, Inc.", which neither the exact nor the
prefix match saw and the similarity (0.29) would have refused (findings item 59,
2026-11-06). Two words swapped ("Energy Fuels" / "FUELS ENERGY") are not matched. A title
carrying **two names of one company** — the trade name, a spaced dash, the legal name:
"PETROBRAS - PETROLEO BRASILEIRO SA", "BrasilAgro - Brazilian Agricultural Real Estate Co"
— is found by either name, and its similarity is that of the closer name: "Petrobras"
scored 0.45 against the whole title, the lookup refused the company's own entry, and the
name index (step 1b) then gave Petrobras Argentina S.A., a former subsidiary — two rebuilds
scraped the wrong company, the second with 48 of its subsidiaries (findings item 136,
2026-11-22). A hyphen inside a word ("Coca-Cola") parts nothing, and the fund hold reads
the whole title. A form word elsewhere stays: dropped anywhere,
"NV Energy" keyed "energy" and took ENERGY FUELS INC as its prefix match
(2026-10-30). A title tagged as an ADR programme ("MTN GROUP LTD/ADR") is skipped
(`is_adr_listing`): that CIK is the depositary's receipt registration, with no
10-K, 20-F or holders of its own, and would give the company a CIK that carries
nothing (the user's choice, 2026-10-30).

**Step 1b — browse-edgar's registered-name index:** registrants whose registered
name starts with the query, in three passes (`_BROWSE_PASSES`): 10-K filers, 20-F
filers, then every registrant. The two filtered passes take the closest name
(`_name_similarity` ≥ 0.55 over the whole list, so a subsidiary listed ahead of
its parent does not win by position). The type-free pass is what finds a filer
with no annual report — a 13D/G holder (Capital Ventures International, Tencent
Holdings Ltd), a Form 4 reporting owner (NESTLE SA), a 13F manager — and, since
it lists the company's holdings, subsidiaries, the depositary's ADR programme and
namesakes abroad alike, it takes an **exact name** only (`mapper.name_key`: legal
form, EDGAR's tag, case, accents and punctuation aside): "Nestlé" scores NESTLE
HOLDINGS INC and NESTLE SA alike by similarity and is NESTLE SA by key; "MFS
Investment Management" scores the Japanese K.K. 1.00 and is neither subsidiary.
An ADR programme ("Naspers Ltd/ADR") is skipped as in step 1. EDGAR holds some
names twice — CITADEL SECURITIES LLC is CIK 0001307720 (SC 13D/G, Form 4) and
0001146184 (broker-dealer FOCUS reports) — and the registrant that files what the
scraper reads wins, then the one that filed last. The index is a prefix search on the
registered spelling, so a query carrying another form word than the registrant's never
lists it: "Independent Franchise Partners, Llp" lists nothing while "independent franchise
partners" lists the 13F filer, whose key the hold already accepts with the form folded.
When the full name lists no registrant of its key, the type-free pass asks once more with
the name's base words (the key's words) and holds the answer to the same exact key **and to
a registrant that files what the scraper reads**: the broader query lists EDGAR's dormant
duplicates alone when the filer is spelled otherwise — "t rowe price group" lists T ROWE
PRICE GROUP INC (five no-action letters, 2015) and never the filer PRICE T ROWE GROUP INC,
conformed surname first (item 59) — and a record with nothing to read (YouTube Inc, CIK
0001343726, two REGDEX of 2006; GitHub, Inc., two Form D) gives the scrape nothing a name
search should decide, so "YouTube LLC" stays unfound and its node lives through Wikidata's
item. One more browse request and one submissions request, never for a name that is its
own base (findings item 69, 2026-11-06 rebuild; guard: Independent Franchise Partners and
Perpetual Investment Management found, T. Rowe's duplicates refused).

**A renamed filer under its old name.** The bulk name list holds former names beside
current ones, and a hit is held against the registrant's CURRENT name, so a filer that was
renamed is dropped — which is right while the name's holder of today is the company meant.
When that holder files nothing the scraper reads, the list's other registrants of the name
are asked before the live index: one that **bore the name** (EDGAR's own `formerNames`,
words and legal form — `_bore_the_name`) **and files what the scraper reads** is taken, the
one that filed last when there are several (`_former_name_filer`). "Oppenheimer Funds Inc"
lists CIK 0000728889 — OPPENHEIMER FUNDS INC from 2002 to 2015, OppenheimerFunds, Inc.
since, 1,003 filings — and CIK 0000841068, which carries the name today and filed four
40-6C/A, the last in 2003; the live index hands back the second alone. The scrape target of
that spelling wrote 1 holding instead of 26 in the rebuild of 2026-12-17 (findings item
285). A holder of the name that files what is read keeps it, renamed namesake or not —
and so does one that **has filed since the other gave the name up**: it is the company the
name means now. Wellington Management Co LLP (CIK 0001633863, 13F notices, last in 2026) is
not Wellington Management Group LLP, which bore the name until 2014. Guard on 1,325 names
(the 190 scrape targets and every company holding a 13D/G, 13F or proxy-table position on
dev, 2026-12-17): taken for Oppenheimer, Janus Capital Management LLC (→ Janus Henderson
Investors US LLC; its namesake last filed in 2007) and CNH Partners LLC (→ AQR Arbitrage
LLC; 2003), not for Wellington, nothing else changed.

**A renamed filer nobody succeeded in the name.** When every registrant the list gives
for a name carries ANOTHER name today, one of them was renamed: the one that bore the name
(words, legal form and a dated span) and files what the scraper reads is taken
(`_former_name_filer` without a holder of today; findings item 287). Magellan Asset
Management Ltd (CIK 0001536105, Barrenjoey Investment Management Ltd since 2026-08-27),
UBS Global Asset Management Americas Inc (CIK 0000861177, "UBS AM, a distinct business unit
of UBS ASSET MANAGEMENT AMERICAS LLC") and Europacific Growth Fund (CIK 0000719603, EUPAC
FUND since 2025-05-01) were scrape targets that reached their filer only through the node
an issuer's scrape had written under the old spelling; a fresh lookup found nothing. Only
from the bulk list — the live index lists names as they are today. Guard on 1,333 names
(the 190 targets and every company holding a 13D/G, 13F or proxy-table position on dev,
2026-12-18): 47 answers changed, every one to the CIK dev already holds for that name — 5
targets (the three above, A I M Management Group Inc /De/ → Invesco Management Group,
Franklin Resources Inc → FRANKLIN TEMPLETON INC), 28 former names kept as aliases
(Philip Morris Companies → Altria, Northeast Utilities → Eversource, Qurate Retail → Old
QVC Group …) and 14 node names. In four the base-word pass had taken a namesake of
the name before (Harris Corp /De/: HARRIS CORP, CIK 0000216374, not L3Harris; Amvescap
Plc/London/, Smith Donald & Co Inc /Nj/, BlackRock Funding, Inc. /DE).

T. Rowe Price Associates, Inc. and Wellington Management Co Llp stay apart: EDGAR conforms
the first surname first (PRICE T ROWE ASSOCIATES INC /MD/, which no prefix query of the
natural spelling reaches; the list has only a dormant T ROWE PRICE ASSOCIATES INC of 2015),
and the second is a living registrant of its own (13F notices). Their scrape targets are
spelled as EDGAR spells the 13G filers (scripts repo, 2026-12-18).

EDGAR answers a company search two ways, and every pass reads both
(`_browse_registrants`): several matches come as a list of registrants (Atom
entries whose `<id>` carries the CIK; the name is lost to a server-side bug and
read from the submissions document, one request each), a single match as that
registrant's own filing feed with a `<company-info>` block. Until 2026-11-06 the
lookup read the list only, stopped after 20-F, and so found neither a name with
exactly one registrant (Sears Holdings Corp, a 10-K filer) nor any holder-only
filer: a holder in the target list for its own holdings had a CIK only when an
issuer's scrape had happened to write it first, and when Tesla's 13D/G page was
lost to the network its seven holder-targets scraped nothing (findings item 63).
Request budget: one browse request per pass, plus a submissions request per list
entry (at most 5 on a filtered pass, 20 on the type-free one).

**Step 2 — EFTS full-text search (fallback):**
For companies not in the tickers file (private companies, foreign names), the
EFTS endpoint can search 10-K or DEF 14A filings:

```
GET https://efts.sec.gov/LATEST/search-index?q="Company+Name"&forms=10-K
```

**Note:** This endpoint is unreliable for SC 13G/13D searches — it returned HTTP
500 and long timeouts during development. It is only used for CIK lookup (10-K
and DEF 14A filings), where it is more stable.

**Another kind of company is another company — unless the register says it was
its name** (findings item 264, 2026-12-15). Until then every vector compared names with
the form, and in the tickers file "Group" and "Holdings" too, cut off:

- 'BRC S.a.R.L.' was BRC Inc. at similarity 1.00; of dev's 11,610 entity names 75
  hit a listed company that is not theirs (eBay Sarl and eBay GmbH → EBAY INC, Tesla
  LLC → Tesla, Inc., Viavi Solutions GmbH → VIAVI SOLUTIONS INC.);
- 20 listed registrants were not found by their own title, because a namesake with
  a shorter one had the same key: Graham Holdings Co → GRAHAM CORP, UBS Group AG →
  UBS AG, TORO CORP. → TORO CO, RIO TINTO PLC → RIO TINTO LTD, FIRST BANCORP /NC/ →
  /PR/;
- two rebuild targets scraped another company at every rebuild, as a character
  prefix: 'Investor AB' → INVESTORS TITLE CO (a North Carolina title insurer),
  'Mitsubishi Corporation' → MITSUBISHI UFJ FINANCIAL GROUP INC.

A form states the **kind** of company, and each language has its word for the
same few kinds (`_FORM_KINDS`): a company limited by shares (Inc, Corp, Ltd, plc,
SA, NV, SE, AG, AB, AS, ASA, SpA, KK), a private limited company (GmbH, Sarl, Srl,
BV, LLC), a partnership (LP, LLP, KG, KGaA). A form of the same kind in another
language is no other company: ROCHE HOLDING LTD is Roche Holding AG — one Swiss
company in three languages, and EDGAR lists no former name for it — ALCON INC is
Alcon AG, and "Walmart Corporation" is Walmart Inc. The first build held the form
itself and lost the target 'Roche Holding AG' in the live guard; the kind was the
user's choice (2026-12-15), knowing its cost: a foreign subsidiary of the same
words and kind ("Viavi Solutions AB", "PBF Energy Limited") is still taken for its
listed parent.

Now every vector holds a candidate to the kind the query states
(`_fits_stated_form`): the tickers file as above, the filtered passes of the name
index before they take the closest name, the type-free pass after its exact key
(which leaves the form aside: 'eBay GmbH', asked by its base word, listed EBAY INC),
and the full-text hit. A candidate of another kind is still the company when its
filer record lists the query's name — words and form — among its `formerNames`
(`_bore_the_name`) — a partnership that became a corporation (KKR & Co. L.P.,
Blackstone Group L.P.), a name that gained its "Group": of the 881 dev names that
found their own registrant, five did not agree with its title, and all five were
such a former name (Expedia, Inc. → Expedia Group, Inc.; Sensata Technologies
Holding N.V. → plc; Liberty Global plc → Ltd.; Atlassian Corp Plc; UTStarcom Inc).
So there is no table of forms by country, which a redomiciled company would break:
the kind is the same everywhere, and the register says which names were one
company's. The cost is one filer-record request for a candidate the kind speaks
against (at most three in the tickers file). The tickers file's titles are read
once per file (`_ticker_rows`).

Guard (2026-12-15, old against new): all 7,579 listed registrants find themselves
(20 did not); of the 190 rebuild targets exactly three change, each to its own
registrant — 'Investor AB' → INVESTOR AB (CIK 0000889232), 'Mitsubishi Corporation'
→ MITSUBISHI CORP (0000877197), 'Perpetual Limited' → Perpetual Ltd (0001647273,
before: Perpetuals.com Ltd); of dev's 11,610 entity names 93 change in the tickers
file: 4 from another company to their own, 88 from another company to none, and
'Western Alliance Bancorp' (a character prefix of WESTERN ALLIANCE BANCORPORATION)
is found by the name index instead.

**A fund vehicle is not its sponsor.** Every vector scores a candidate with
`_name_similarity` (≥ 0.55), which is 0 when the candidate's name adds a fund
word the query lacks (fund(s), trust, ETF(s), portfolio(s)). An asset manager
files 13F and 13G, never a 10-K or a proxy, so the first full-text hit for its
name is often its own fund trust's: "Baillie Gifford & Co" (CIK 0001088875)
matched the DEF 14A of BAILLIE GIFFORD FUNDS (CIK 0001120543) at 0.84, and the
manager's node carried the funds' CIK until the 2026-10-29 rebuild. Now the
search answers "not found", and the manager's CIK comes from its own 13F
filings. A query that names the vehicle ("Vanguard Funds") still finds it;
"iShares" no longer finds iShares Trust.

---

## A person or a company: what the filer's record says

A CIK is one filer, a human being or a company, and the name alone does not always tell which
(findings items 368 and 381):

- "Bank", "Corp", "Sa", "Sas", "Se" and "Trust" are legal forms, and surnames: some twenty people
  of EDGAR's list of 1,064,697 names bear one. Paul de Sa, a director of Cogent, stood on dev as a
  company, "Sa" being Société Anonyme.
- "Doe Jane" and "Eversource Energy" are both two capitalised words.

EDGAR's record of the filer, its `submissions` document, does tell. What it gives, for 400 people of
dev and for the 3,216 companies there that have one (December 2026):

| In the record | People | Companies |
|---|---|---|
| a tax number ("000000000" counts), a telephone number, the end of a fiscal year, a state of incorporation or a business address | 11 | 3,206 |
| a mailing address and none of these | 385 | 10 |
| no address at all, and none of these | 4 | 0 |

The ten are the eight people who stood among the companies, and two trusts that file under the number
of their trustee. So `sec_filer.is_a_human_being(cik, name)` says yes where

- the record gives a mailing address and none of the rest,
- the record's name has no legal form, or one that is a surname in a surname's place: the first word
  (`mapper.form_is_a_surname`),
- the name asked about is the record's, the same words in any order. That leaves out the two trusts;
  an estate is left out by its name.

A yes is a proof, a no is none: a record can be lost, and fifteen of the 400 people give more than an
address, or not even that. Then the name and the type code a filer states decide, as before. Of the
140 names of EDGAR's list that begin with one of the six words and have no other legal form, the rule
finds fourteen people and no company; six more people are registered with more than an address. BANK OF
ALMA /TA, a transfer agent of 2002, gives nothing at all, hence the address.

The record is asked for only where the name does not settle it:

- a reporting owner of a Form 3/4 whose surname reads as a legal form
  ([Insiders](insiders.md#a-persons-only--a-company-is-kept-as-filed));
- a filer or co-filer of a 13D/G who states an entity's code under a name of a person's shape, or "IN"
  under a name with a legal form ([13D/G](13dg.md));
- a manager who files a Form 13F under a name without a legal form, or with one that can be a
  surname ([Form 13F](13f.md)).

"Paul de Sa" as a proxy or a signature page writes it has no number to ask about.
`mapper.has_entity_suffix` therefore does not take "Sa" after "de" for a legal form: the three such
names of the list are people.

---

## Former names → aliases

The submissions JSON carries `formerNames` (prior registered names under the **same
CIK** — e.g. *Meta Platforms, Inc.* ⟵ "Facebook Inc"). EDGAR has no distinct-entity
successor link, so these are a rename of one legal entity, not a `SUCCEEDED_BY`
edge. `fetch_former_names(cik)` reads them **with the day each ended** (the entry's
`to` timestamp, cut to the day: `"Facebook Inc|2021-10-27"`, the `app.former_names`
format) and `_upsert_entity_by_name` folds the plain names into the entity's
`aliases` + `search_text` (merged, never clobbering existing aliases), so the old
name is searchable ("Facebook" → Meta Platforms), and the dated entries into
`former_names` (unioned by name and date), from which `/relationships/history`
tells the timeline "Renamed: Facebook Inc → Meta Platforms, Inc." under 2021. A
`formerNames` entry without a `to` is kept undated (`"NAME|"`) — searchable, but
with no place on the timeline. `aliases` is thus a merged bag — EDGAR's former
names beside Wikidata's aliases, which can name another company — and a rule
that asks "is this the filer's own name?" reads `former_names` through
`former_names.of_node`, never `aliases` (the Exhibit 21 own-row rule, findings
item 58).

**A company nobody scraped has EDGAR's present name too** (findings item 371). It is
written from a statement of its holder or of what it holds, which spells the name of that
day. On 2026-12-29 dev showed 91 companies under a name they had given up: the present
Match Group, Inc. (CIK 0000891103) stood there as "IAC/INTERACTIVECORP", and the subsidiary
that had given that name up on the same day, now Match Group Holdings II, LLC, as "Match
Group, Inc.". So a company about to be written with a CIK is asked for at EDGAR
(`graph_writer._filer_as_registered`, one request, none inside a scrape or a pass that has
the record at hand). What the record says of the filing's name decides (`_outdated`):

| The filing's name is … | The node gets |
|---|---|
| the present one, in any spelling | the filing's spelling, and the former names with their dates |
| one the filer gave up | EDGAR's present name, and the former names with their dates |
| the present one cut short, or a security's title ("BIGLARI HOLDINGS INC-B", "OFFICE PROPERTIES INCOME TRU": Barclays, T. Rowe Price and Wells Fargo name the issuer so on their covers) | the same |
| anything else (a trust under its trustee's number, "Peak XV Partners" where the record still says "Sequoia Capital India") | the filing's name, and no former names |

The company is then looked for under its present name, so that it joins the record GLEIF
has of it. A company renamed while it stands in the graph takes the new name from the first
statement that uses it: a name the node does not know is asked about (`_renamed`), a known
one never. Without an answer from EDGAR the filing's name stands.

**A former name has a time span, and lookups respect it** (2026-10-30). A name
counts as the company's on a day only while it was in force (`former_names.ended`
/ `ended_keys`): `name_search.resolve_best_entity` and `/search` rank a node whose
current name or alias is the query above one where only an **ended** name is
(`_rank`'s first key: 0 in force, 1 ended, 2 no match), so a renamed company is
still found by its old name when nobody bears it now ("Facebook" → Meta), but
loses it to the company that does. The case: BlackRock's pre-2024 filer, CIK
0001364742, "BlackRock Finance, Inc." since 2024-09-26, kept "BlackRock, Inc."
among its aliases and carried Wikidata's Q219635; with two exact matches the item
id won, and the Exhibit 21 run for "BlackRock" read the old filer's 2024 list and
never the new parent's (~80 subsidiaries, 2026-10-29b rebuild). `on` (an ISO day)
asks for another day — before the rename the old filer is "BlackRock Inc." again.
For the dates to exist, a company other companies' statements name is written **under
EDGAR's current name with its dated former names** (next paragraph), and a filer the
Wikidata pointer writes carries them too (`register_pointer.write_from_edgar`). The Wikidata writer refuses an item whose
ids name a node only under an ended name (`register_pointer.stale`, below the
contradiction rule), and the suggestions report lists such a pair as refused.
GLEIF's previous legal names count too (findings item 16a, 2026-10-30). GLEIF types
every other name; `gleif_lei_cdf._other_names` sorts them: transliterations and
alternative-language legal names stay current (`other_names`), trading names go to
`gleif_trading_names` (searchable, never a legal name), PREVIOUS_LEGAL_NAME to
`gleif_former_names` as `app.former_names` entries — a property of its own, because
GLEIF's bulk writer overwrites what it sets and a GLEIF record can sit on an EDGAR node
(`legal_identity`) whose `former_names` hold EDGAR's dates. Every reader takes both through
`former_names.of_node`: search ranking, the timeline, the stale checks, merges. A
previous name is dated only when it is the only one: the day before the latest COMPLETED
CHANGE_LEGAL_NAME event took effect, as the golden copy states the day (the 2024 BlackRock
parent: "BLACKROCK FUNDING, INC.|2024-09-30"; the API's UTC instant maps back through
`register_pointer._api_day`). With several GLEIF names no event's AffectedFields (none of 77
on dev) and lists them in no fixed order (FMR oldest first, Barclays newest first), and a
change can go unrecorded (Blackstone 2021), so they stay `"NAME|"`: ended today, unknown
on a past day. Of dev's 306 previous names, 60 carry a date. Dating every rename since 2018
from GLEIF's monthly archive is a separate, parked option.
