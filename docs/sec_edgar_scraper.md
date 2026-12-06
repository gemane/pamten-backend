# SEC EDGAR Scraper — Research & Implementation Notes

## Overview

The SEC EDGAR scraper collects three types of data for US-listed companies:

1. **Large shareholders** — investors who filed SC 13D or SC 13G disclosures (>5% ownership)
2. **Executives and directors** — officers and board members from Form 3/4 insider reports
3. **Subsidiaries** — the statutory subsidiary list from Exhibit 21 of the 10-K
   (Exhibit 8.1 of a 20-F), via `manage.py sec-ex21` (manual-first)
4. **Private-company boards** — related persons from the newest Form D, via
   `manage.py sec-formd` (manual-first)

No API key is required. All endpoints are public. The SEC requires a descriptive
`User-Agent` header identifying the application and a contact email.

---

## Where the code lives

`sec_edgar.py` is the entry point (`scrape_company`). Until November 2026 it
was one file of 5,100 lines; it was split by what each part reads, with no
change of behaviour. All of it is in `backend/app/scraper/`:

| Module | What it holds |
|---|---|
| `sec_edgar.py` | `scrape_company`: one company's scrape, calling the readers below |
| `sec_client.py` | The HTTP client, the retry, requests lost to the network, the filer record (`_submissions`) with its per-scrape and per-pass memo, CIK and URL helpers |
| `sec_lookup.py` | A name → its filer: the tickers file, EDGAR's name index, the bulk name list, a person's CIKs |
| `sec_filer.py` | What a filer's own record says: country, headquarters, website, SIC, former names, LEI, the annual report's cover |
| `sec_13dg.py` | An issuer's 13D/G statements (`fetch_ownership_filings`) |
| `sec_13dg_text.py` | Reading a statement's cover page and text; the stake arithmetic |
| `sec_13dg_xml.py` | Reading a structured statement (the XML filed since December 2024) |
| `sec_holdings.py` | A filer's own 13D/G statements (`fetch_filer_holdings`) |
| `sec_insiders.py` | Form 3/4/5 insiders, 8-K departures, an insider's holding |
| `sec_shares.py` | Shares outstanding, the denominator of a stake |
| `sec_13f.py` | Quarterly 13F holders, a manager's affiliated filers |

These modules call each other's functions through the module
(`sec_client._get_text(...)`, not `from sec_client import _get_text`), so a
test that patches a function in its home module reaches every caller. The
other SEC readers (`sec_ex21.py`, `sec_roster.py`, `sec_formd.py`, `sec_f6.py`, `sec_ads.py`,
`sec_class_end.py`, `sec_acquisitions.py`, `sec_names.py`, `proxy_statement.py`)
and the writer (`sec_writer.py`) were separate files before.

## APIs Used

| Endpoint | Purpose |
|---|---|
| `https://www.sec.gov/files/company_tickers.json` | CIK lookup for all listed companies |
| `https://data.sec.gov/submissions/CIK{cik}.json` | Company filing index (recent filings metadata) + `formerNames` |
| `https://www.sec.gov/cgi-bin/browse-edgar?output=atom` | SC 13D/13G filing list per company (Atom feed) |
| `https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/` | Individual filing documents |
| `https://efts.sec.gov/LATEST/search-index` | Full-text search (fallback for company CIK lookup only) |

**Rate limit:** 10 requests/second. The scraper sleeps 0.12 s between every request.

**Stalls and the one retry.** Every request goes through `sec_client._response`
on one pooled client: the ticker file, the browse searches and the archive
documents alike. sec.gov leaves about one request in 30 hanging: no byte
arrives, sometimes a 503 after 24–27 s. Measured 2026-11-02, 4 of 120 plain
archive GETs hung, 120 of the run's 142 s. It is not a rate limit (still 2 in
120 at 0.6 s spacing) and not a worn-out connection (a hang hit a connection's
1st request as often as its 86th). The next request, on a new connection,
answered in 0.1–0.2 s every time. So the read timeout is 10 s (`READ_TIMEOUT`;
it is the gap between bytes, not the whole download, and the slowest normal
answer measured begins in 0.63 s), and a `ReadTimeout`, a `ReadError` or a
`RemoteProtocolError` gets **one** retry, the same single retry a 429 or 503
gets (`Retry-After` honoured, capped at 30 s). One retry in all: a stall followed
by a 503 raises. A connect error is not retried. Each retry logs a warning
(`SEC EDGAR: ReadTimeout on <url>, retrying once`), so a rebuild log counts the
stalls. The DEF 14A reader (`proxy_statement.py`) goes through the same
`_response` since findings item 42; it had its own `httpx.get`, without the
retry, the cache or even a status check. Before this, a stall cost 30 s and the caller dropped the data (findings
items 38 and 41): the 2026-11-01 rebuild's run-all took about 2× as long as
the one before on the same requests.

**When the retry fails too: a `partial` run.** A whole section of a company
scrape rests on one request: the 13D/G owners on the browse feed, the insiders
and the filer-side holdings on a submissions file. That request's failure used
to come back as `[]`, the answer of a company with no such filings, and the run
ended `ok`. The 2026-11-01 rebuild lost Gitlab's owners (36 → 17), HubSpot's
(30 → 14) and Embraer's (10 → 4) this way (findings item 41). Now
`scrape_company` opens a collector (`_failed_sections`) and each of the three
records its section when its request fails for a reason other than a 404
(`_section_failed`; a 404 is EDGAR saying there is nothing). The runner then:
writes what arrived; returns `status: "partial"` with `failed_sections`; logs
an ERROR; and stamps the company with `scrape_incomplete_at`, so the next
on-demand request scrapes it again after the cooldown, not after 30 days. The
run log row is `partial`, its `error` naming the sections. Existing 13D/G edges
are never closed by a missing answer: the 13D/G path does not stale what a run
did not see, so a live refresh that loses the section keeps the stored owners.

**A single lost request is told and counted.** Per-filing failures (one index
page, one Form 4, one 13D/G document) still drop just that filing, so the
scrape goes on; about twenty callers swallow the error. Until 2026-11-03 the
only trace was the "retrying once" line written *before* the retry: the
2026-11-02 rebuild logged 85 of them and could not say which lost a filing (a
Form 4 stalled during Morgan Stanley's scrape, whose count was 70 against 75
before; findings item 45). Now `_response` itself tells every request that
ends in an error other than a 404 — a retry that failed too, a 429/503 that
came back twice, and the errors it does not retry (a refused connection, a
500, a 403):

    SEC EDGAR: request lost (ReadTimeout, after the retry) on <url>

The 429/503 retry logs a line of its own (`HTTP 503 on <url>, retrying once
after N s`). `run_scrape_sec_edgar` wraps the scrape and its writer's lookups
(an insider's own Form 4) in `collect_lost_requests()` and returns the count
as `lost_requests`; the run stays `ok` (or `partial`, for a lost section) and
its run-log row's `error` adds `N request(s) lost to the network`. A rebuild
compares companies by that count: a target whose number dropped while it lost
requests is the network, not the code. The other SEC runners (Exhibit 21, 13F,
acquisitions, holdings) get the log line, not the count.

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

**A former name has a time span, and lookups respect it** (2026-10-30). A name
counts as the company's on a day only while it was in force (`former_names.ended`
/ `ended_keys`): `search.resolve_best_entity` and `/search` rank a node whose
current name or alias is the query above one where only an **ended** name is
(`_rank`'s first key: 0 in force, 1 ended, 2 no match), so a renamed company is
still found by its old name when nobody bears it now ("Facebook" → Meta), but
loses it to the company that does. The case: BlackRock's pre-2024 filer, CIK
0001364742, "BlackRock Finance, Inc." since 2024-09-26, kept "BlackRock, Inc."
among its aliases and carried Wikidata's Q219635; with two exact matches the item
id won, and the Exhibit 21 run for "BlackRock" read the old filer's 2024 list and
never the new parent's (~80 subsidiaries, 2026-10-29b rebuild). `on` (an ISO day)
asks for another day — before the rename the old filer is "BlackRock Inc." again.
For the dates to exist, a filer a filing spells under a name EDGAR no longer gives
its CIK is written **under EDGAR's current name with its dated former names**
(`graph_writer._filer_as_registered`, when the name match is refused by
`_not_this_filer`), and a filer the Wikidata pointer writes carries them too
(`register_pointer.write_from_edgar`). The Wikidata writer refuses an item whose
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

---

## Finding a Company's CIK

Every EDGAR entity has a Central Index Key (CIK) — a zero-padded 10-digit integer.
It is required to locate filings.

**Step 0 — the CIK the database already holds (2026-10-27):**
Before any search, the runner resolves the query to its node with the same
credible-match resolver the Exhibit 21, acquisitions and 13F passes use
(`runner_sec._stored_sec_cik` → `resolve_best_entity`). When that node carries a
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

Matching is done by normalising both the query and the `title` field: EDGAR's
tag ("/NEW/") dropped, lowercase, punctuation and the legal forms at the END
(Inc, Corp, LLC, Group, Holding, etc.) stripped, then compare. Exact matches win;
prefix matches are the fallback; then a title with the **same words in another order**,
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

## Large Shareholders — SC 13D / SC 13G

### What these forms are

Any investor who acquires more than 5% of a public company's shares must file
with the SEC within 10 days:

- **SC 13G** — passive investor (no intent to influence management). Typically
  institutional investors: mutual funds, index funds, ETFs.
- **SC 13D** — active investor (may seek board seats, push for changes).
  Typically activist funds or founders with large stakes.
- **/A suffix** — amendment to a previous filing (e.g. SC 13G/A).

Both forms have a standardised cover page. **Item 13** is mandatory and states
the percentage of shares beneficially owned.

### The form rename (and the two years it cost us)

EDGAR's browse `type=` is a **prefix match**. The December-2024 beneficial-ownership
modernization renamed the schedules from `SC 13G` to `SCHEDULE 13G`, and the two sets
are disjoint — so a request for `type=SC 13` silently stopped returning anything filed
after early 2024. Measured on Apple (CIK 320193): `SC 13` gave a newest filing of
**2024-02-14** while `SCHEDULE 13` gave 2026-04-29.

We now ask for **`type=SC`**, which spans both eras. The `SC TO-*` / `SC 14*` noise it
also matches is dropped by the `"13" not in form_type` test before any request is spent.

### Structured filings (schema X0202)

The same modernization made these filings machine-readable:
`{ARCHIVES_URL}/{cik}/{accession}/primary_doc.xml`. The **subject's** CIK works in that
path, so it is built from the Atom feed alone — no index-page fetch, which makes the
modern path *cheaper* than the legacy one (one request per filing instead of two).

Which path a holding came through is recorded on its claim and edge as
`read_from` (data-model.md, *How surely it was read*): `field` for the XML,
`form` for a legacy cover page read by the regexes below — the rows are the
SEC's own numbered items, so the labels are fixed and only the figure is read,
which is why it grades above a layout reading and well above prose. The two
paths used to be indistinguishable afterwards — both cite the index page — and
the text path is where every misread 13D/G came from (Bozano, Altria). Among
SEC's own claims the field beats the form; it never outranks a more credible
source. The filer side (`fetch_filer_holdings`, what a filer owns) reads each
filing in the format it has, and each row carries its own `read_from` — both
writers of those rows, the company scrape and `run_sec_holdings`, record it
(`run_sec_holdings` used to stamp `field` on every row).

**The filer side's old filings** (findings item 44). A "SCHEDULE 13G/13D" is
read from its XML (`field`). An "SC 13G/13D" — everything before December 2024 —
has no `primary_doc.xml`; until 2026-11 the filer side asked for it anyway, a
certain 404 on every old filing (up to 175 per filer and scrape, never cached,
because the SEC cache keeps only answers — 76 of the 85 sec.gov stalls of the
2026-11-02 rebuild hit those requests, Altaba alone 484 s) and read nothing.
Now `_parse_holding_filing_text` reads it like the subject side's legacy path:
the filing index page names the subject company with its CIK and links the
cover document; the filer's own cover page (`_cover_page_for`, a joint filing
has one per reporting person) gives the percentage, and the cover's date of
event and Item 5 box the rest (`form`). The filer's submissions index also lists
13Gs that OTHERS filed about it (Delta: 166 of 175); those are recognised from
the index page alone (subject = filer) and cost no second request. The index
page's subject is the filing agent's word, so the cover's "(Name of Issuer)"
must agree with it or with one of the subject's EDGAR former names (a 2016
"Yahoo! Inc." cover against ALTABA INC.), else the filing is dropped. What this
adds: pre-2025 stakes the filer side never saw — Altaba → Alibaba (11.0 % in
2019, final 0.2 %), Delta → LATAM, Clear Secure, Gol. Old stakes no newer
filing restates stay open and are dimmed by the `not_restated` stale pass like
any other 13D/G edge. Both kinds of request are answers, so the SEC cache serves
them on every later run.

**The filer side's own block, and its bloc** (findings item 98). A joint filing
has one reporting-person block per party, and the filer side read the FIRST
block's row 13 as the filer's stake: Tencent's 13G/A on a holding listed its
subsidiary first (50.6 % instead of Tencent's 55.5 %), and BRC's May-2026 13D/A
on AB InBev starts with the Stichting. Now `_filer_person` picks the filer's own
block — by CIK on a 13D, by name on a 13G (whose blocks carry none), the first
only when neither matches. Then the issuer side's split (above) is applied —
but only to a filer that **votes more shares than it can dispose of**, alone or
jointly (`_votes_others_shares`): the excess is other parties' shares under a
voting agreement. BRC votes 1,031,302,286 AB InBev shares and disposes of
769,317,631 → no own stake, 52.3 % voting; Altria → 8.1 % own, 51.9 % voting.
Written as stakes they summed AB InBev to 110 %. A parent filing with its own
subsidiaries ticks "member of a group" too (Berkshire's nine reporting persons
on DaVita), but disposes of every share it votes: row 13 is its stake, held
through those subsidiaries, and stays one. On dev, 77 of the 83 filer-side
holdings the unconditional split would have changed were such families (Bank
of America, General Atlantic's funds, SoftBank on Sprint); the rule changes 6.
The issuer side writes only the bloc for those families — a voting group, its
members without a stake — while the filer side, which writes one edge from the
filer and no co-filer beside it, keeps the parent's percent.

**A voting group or a joint filing** (findings item 103, 2026-11-11). The issuer side
draws every joint 13D as one node over its co-filers, but most are not a group voting
anyone else's shares: of the 44 joint 13Ds behind dev's 27 groups, read in full, two name
an agreement over the votes — AB InBev's (BRC, the Stichting, Eugénie Patri Sébastien …:
the Voting Agreement) and the New York Times' (the Ochs-Sulzberger family trust, a
stockholders' agreement, a group under Rule 13d-5). About 30 are one controlling chain
filing together as Rule 13d-1(k) allows (Berkshire with its insurers on DaVita, Icahn's
entities, SoftBank's funds, Glencore's companies, Alibaba's, Embraer's), about 8 one family
with its trusts and companies (Sands, Miller, Cohen, Slim). The "member of a group" box
does not tell them apart: Glencore, Alibaba, the Slim family and News Corp's Murdoch trust
tick (b), "not a group"; Berkshire and ValueAct tick (a) for one parent's own entities.
So `sec_13dg_text._is_voting_pact` — a 13D with co-filers whose text (the XML's Items 4 and 6,
or the whole text filing) names a voting agreement, a stockholders' or shareholders'
agreement or a voting trust, and whose persons do not all tick (b) — decides the node's
`kind`: `voting_pact`, named "Voting group · N parties", or `joint_filing`, named "Joint
filing · {filer} and N affiliates". How each statement's row 13 is read, and that the
node's edge carries votes only, stay as they were: counting a joint filing's figure once
as a holding would add a controller's own statement and its vehicle's (Lennar: Stuart
Miller 60.4 % beside MP Alpha Holdings' 58.6 %) — findings item 107.

**The group's edge is typed by the bloc** (findings item 204, the user's option A of
2026-12-04). The edge carries the bloc's voting power and no stake, so its kind of holding
(`ownership_type`) comes from that figure on the thresholds every holding uses — full from
99 %, majority over 50 %, controlling from 20 %, minority below (`runner_sec.group_ownership_type`).
Until then it took the filing's own type, which is the FILER's percentage or, with none,
the form's (a 13D reads "controlling"): of 180 open group edges on dev, 106 disagreed with
their voting power — the Schwartz family's 97.2 % of Bio-Rad and Charles Ergen's 50.9 % of
EchoStar read "minority", Embraer's 81.9 % of Eve "controlling", Fairmount's 19.99 % of Jade
"controlling". A 13D group under 20 % is "minority" like any holder: the form says why it
was filed, not how much it votes. With no bloc figure at all the filing's type stays.

**There are two schemas, one per schedule**, and they spell the same facts differently:

| | Schedule 13D | Schedule 13G |
|---|---|---|
| person container | `reportingPersonInfo` | `coverPageHeaderReportingPersonDetails` |
| issuer CIK | `issuerCIK` | `issuerCik` |
| percent | `percentOfClass` | `classPercent` |
| aggregate | `aggregateAmountOwned` | `reportingPersonBeneficiallyOwned…Shares` |
| person CIK | `reportingPersonCIK` | absent — name only |

`_parse_13dg_xml` picks the layout by **which container is present**, not by the form
string or namespace URI, so a schema bump that keeps the shape keeps working. Written
against 13G names alone — as `_parse_holding_filing` originally was — a reader returns
`None` for every 13D without saying so.

Two traps worth naming:

* **Scope every per-person read to that person's element.** The same tag recurs once per
  reporting person *and* again under `items` with a different value. Wellington's Nasdaq
  13G/A carries 5.4 / 5.4 / 5.4 / 5.1 on the cover and 5.36 below it; a document-wide
  `.//` lookup hands all four members 5.4.
* **Absent is not zero.** `_split_stake` reads "no sole-dispositive row" and "sole
  dispositive of nothing" as different facts, so `_xml_num` returns `None`, not 0.
* **The filer's CIK belongs to the filer's block only.** `_select_person` takes the
  block whose `reportingPersonCIK` is the filer's (`headerData … <cik>`). 13G blocks
  carry no CIK, so a lone block is the filer, and among several the filer is the block
  named as EDGAR names the CIK (`fetch_filer_name`, asked only then; the same words in
  any order once the legal form is dropped, `_same_filer_name`). It used to fall back to
  the first block and pair that name with the filer's CIK: Berkshire's 13Gs list Warren
  E. Buffett first, and a Person "Warren E. Buffett" `sec:0001067983` (Berkshire's CIK)
  held twelve of Berkshire's stakes (findings item 21, 2026-10-31). When no CIK-less
  block is the filer, the filing is skipped rather than written to someone else.
* **Item 8 `HC` is not an entity code.** It means a parent holding company *or a
  control person*: Berkshire Hathaway Inc. files as HC, and so does James Dondero on
  NexPoint's 13D/A. `_individual_by_code` returns `None` for it (the runner then decides
  by the CIK's existing vertex and the name), reads every code a box lists ("HC, CO"
  is a company), and IN is the only individual code. Read as an entity, HC made an
  Entity "Dondero James D" with his CIK, which his Form 4 then gave a Person node too.
* **An older cover may write the type out instead of coding it.** Creative Planning's 13G
  of 2020-01-30 says "Type of Reporting Person (See Instructions) Investment Adviser". With
  no code read, the name's shape decided, and two capitalised words made the adviser a
  Person (findings item 177). `_reporter_type_in_words` reads the instructions' wording for
  each code (individual, investment adviser, corporation, partnership, bank, broker-dealer …)
  — only where it follows the label directly, so prose further down is not the type; a
  "parent holding company" says nothing, as `HC` does not. A code, where one is printed, wins.
* **The code stands after "(See Instructions)", and there are sixteen of them.** Most
  covers print the form's own "(See Instructions)" between the label and the code; the
  reader allowed only non-letters there, so "TYPE OF REPORTING PERSON (SEE INSTRUCTIONS)
  CO" read as no type, and it did not know IV (investment company), FI (non-U.S.
  institution) or CP (church plan). With no type the name's shape decided: American
  Express Co, Harris Foundation, ETF Series Solutions, Vanguard Specialized Funds and
  Carmignac Gestion were Persons (findings item 185). `_TYPE_CODED` reads the box,
  `_reporter_type_code` hands the code on. Of dev's 1,577 cover-read statements the type
  of 530 more is read now (493 companies, 37 people); none read before changed.
* **A group member is spelt as its own cover page spells it.** The submission header
  writes every co-filer in capitals ("ABIGAIL BENNETT", "RSS BUSINESS HOLDINGS LP",
  "WILDSTAR PARTNERS LLC"); the member's own cover page writes "Abigail Bennett", "RSS
  Business Holdings LP", "WildStar Partners LLC". `_type_members_from_covers` takes the
  page's spelling when every word is the same (findings item 188) — 85 of the 108 header
  members behind dev's groups. No casing rule is applied to a company: it would write
  "Rss" and "Wildstar", and a company no page spells stays as the header has it ("IPH GP
  LLC", "JSC COALMETBANK"). A **person** still in capitals — the filer said IN — gets a
  name's ordinary casing (`shown_member_name`, by the person rule
  `person_display_name` — the company rule would keep "XI" and "SA" in capitals, findings
  item 225): a header person without a page, and a structured schedule's
  block typed in capitals ("DAMIAN BEAUCHAMP" → "Damian Beauchamp"). The casing only: the
  order of a member's words is `_member_name`'s (item 187).
* **IN beside an entity code decides nothing.** "IA, IN" on the one cover page Austin W.
  Marxe and David M. Greenhouse share speaks of two reporting persons, and the filer
  record is both names. `_individual_by_code` returns `None` for such a box, as for `HC`
  alone; "IN, HC" is still an individual.

Numbers appear both as `0` and as `1598232.00` — parse through `float()`.

The XML has no shares-outstanding field. Prefer the figure the filer states in
`commentContent` / `comments`; derive `aggregate ÷ percent` only as a fallback, since
`percentOfClass` is often two significant figures.

### The counts, not only the quotient

A share count is what a filing *states*; a percentage is a division we perform
against a denominator that moves. So `shares` and `shares_outstanding` are stored
on the OWNS edge beside `stake_percent`, and the pop-up shows them, because a
quotient alone cannot be rechecked or recomputed.

What that makes visible, on AB InBev:

```
Altria   159,121,937 of 1,965,328,900  = 8.10%   (2025 filing)
Bevco    102,862,718 of 1,730,242,027  = 5.94%   (2020 filing)
```

Bevco's holding has not changed since 2020; it reads 5.9% only because it is
divided by a five-year-old total. Against the current one it is 5.23%. Without
the counts that is invisible — the two percentages look equally current.

**The date of event.** Each cover states the day its numbers were true — 13D
`dateOfEvent`, 13G `eventDateRequiresFilingThisStatement` (a quarter-end for
the passive filers), "(Date of Event Which Requires Filing of this Statement)"
on the old HTML covers — and the filing date (`source_date`) is when it was
said, often weeks later. It is stored as `event_date` on every 13D/G edge (the
holder's, a voting group's, a filer's own holdings), replaced by each newer
filing and cleared when one states none; an unreadable date is `None`, never a
guess. The edge and the claim keep only the latest amendment; a change in a
holding at or above 5 % keeps the overwritten statement as stake history
(data-model, *Stake history*), which time travel and the timeline's 5 %
crossings read — a sub-5 % holding still shows today's stake in a past year.
**How long a statement speaks.** A 13D/G is never withdrawn — a holder who
sells down files an amendment (an exit at 0 % closes the holding, a lower
percentage updates it), and one who simply stops filing leaves the last
statement standing. The register tier is exempt from the community stale pass,
so a 13G/A from 2014 stood at full strength beside this year's. Since
2026-10-25 `manage.py mark-stale` also dims a holding whose last 13D/G is
older than its form's restatement window (`stale_reason = not_restated`,
`stale_since` = that filing date; `maintenance.RESTATEMENT_WINDOW_DAYS`): a
13G was restated within 45 days of every year end while anything changed, so
15 months; a 13D is amended only on a material change, so five years — and so
is a 13G filed since 2024-01-01 (`MATERIAL_CHANGE_13G_SINCE`): the SEC's 2023
amendments (Release 33-11253, compliance from 2024-09-30) replaced the annual
amendment with one within 45 days of a quarter with a *material* change, so the
last annual round fell in February 2024 and a 13G filed since has nothing due
while its stake holds. Until 2026-11-01 the 15 months applied to every 13G and
dimmed 126 dev holdings filed since 2024 — Berkshire's 35 % of Sirius XM
(13G/A 2025-02-14), BlackRock's 5.58 % of DaVita (2025-04-25) — whose silence
meant "no material change" (findings item 33). A 13G below 5 % that ticks Item 5
is dimmed as `final_report` regardless (*A last report is not an exit either*). Dimmed, never closed — silence is not a sale —
and the next amendment the scraper reads clears the mark with the refresh.

A holder who files both — Musk's 13G/A says 19.9 % of the class, his Form 4
holdings compute to 28.4 % — has ONE claim from this source: the 13D/G
statement, which the Form 4 never overwrites (*Of record versus beneficial*,
under Form 4 below). The company scrape also runs inside
`one_statement_per_run()`, so a run that did write a claim twice would still
record only its last figure, never a flap.

**So older holdings are restated** (`_restate_against_newest_denominator`, at the
end of `fetch_ownership_filings`). Among the schedules about one issuer, the
newest stated total per share class wins (BRC's May 2026 13D/A: 1,972,133,054),
and every older filing with a count of its own is re-divided by it: Bevco
102,862,718 → **5.22 %**, Altria → 8.07 %. The edge (and its claim) keeps the new
`shares_outstanding` and `denominator_date` — the date of the filing the total
comes from — so the panel can say the count is 2020's and the total 2026's. A 13D
must be amended for any change of 1 % or more, which is why an unamended count
still stands. Left alone: a bloc-only row (no stake of its own), an ended
holding, another share class, and a total that moved more than 2× — a split
makes an old count meaningless. And only a count that *is* the filed stake is
divided again: when `shares ÷` its own total is not the percentage the filer
stated (beyond rounding — 5 % of it, at least 0.15 points), the count is not the
holding, and a new total would turn that mismatch into a confidently wrong stake. Classes are compared by `_class_key`, which reads
"Ordinary Shares … and American Depositary Shares, each of which represents one
(1) Ordinary Share" as the ordinary shares it is.

**The filer side keeps a restatement of the same statement** (findings item 208). Only the issuer
side sees every statement about a company, and so the newest total; the filer side
(`run_sec_holdings`, the company scrape's own `holdings`) reads one statement and has only its
filed percent. Both wrote the one claim, in turns: Berkshire's 13G/A on Lennar
(0001193125-26-417254, 26,034,436 shares) read 12.5 % from Berkshire's scrape and 12.3709 % from
Lennar's, and each turn was a stake change in the history — 12.5 → 12.3709 → 12.5 → 12.3709 in
one rebuild, two rows identical; Berkshire's five holdings, Unilever's of Magnum, Barclays' of
Shentel and three more flapped so. A filer-side write passes `filed_figure_only`, and
`_kept_restatement` keeps the open edge's restated stake, total and `denominator_date` when the
edge holds the SAME statement (the accession, whichever CIK's folder the URL goes through) with
the SAME count. A newer statement, or another count, is written as it is filed; the issuer side
never sets the flag — its verdict to restate or not is the one that knows every total.

**Both numbers of a restated statement are kept, in either order** (findings item 213). The
restatement leaves what was filed on the filing (`filed_stake_percent`), the writer hands it to
the claim, and the stake history writes the filed percent on the statement's day and the
recalculated one on the day of the total — marked `restated`, with the total and its class. Before,
the pair was written only when the filer side had written first (the claim's first statement
writes no row, and an issuer-side first statement is already recalculated): rebuild 2026-12-04 had
JPMorgan → HubSpot 7.3 → 7.447 because HubSpot's 13D/G section was lost to the network and read
again after JPMorgan's scrape; rebuild 12-04b, where it was not lost, had no row. A recalculated
row is not a crossing of 5 % on the timeline; the company's timeline shows the new total once.
See data-model, *Stake history*.

**A percent that assumes the filer's own conversion takes no part** (`own_conversion`,
`sec_13dg_text.assumes_own_conversion`; findings item 169). Rule 13d-3(d)(1) counts the shares a
filer may still acquire — units to exchange, a convertible class, notes, warrants — in its count
and in its total, for that filer alone. NGP's 13G on Infinity Natural Resources: 9,631,441
exchangeable units, **38.7 %** of 24,868,941 (15,237,500 Class A + its own). Divided by a newer
Class A count of 18,761,935 — which holds none of those units — it read 51.3 %; the RBC
Millennium trust's 60.3 % of Symbotic read 86.6 %; three statements on Dick's Sporting Goods'
Class B, 15.4 % each, read 18.5 %. Such a stake stays as filed, and its total is never the class
total another holder's count is divided by. It is recognised by the statement's words ("assumes
conversion of all of the Reporting Person's …", "as increased by … issuable") or by its
arithmetic where the words name only the class total: the filed percent is count ÷ (stated total
+ count) within 0.1 points and not count ÷ stated total (Dick's: 12,056,390, "based on
66,398,273 shares of common stock", 15.39 %). On dev 12 of 1,324 restated statements were of
this kind. Their percents still do not add up with other holders' — each assumes only its own
conversion.

`_shares_held` takes **dispositive** power, not voting: what a filer can sell is
what it owns. Sole where it has any, else the shares it disposes of jointly (BRC
can sell nothing alone, but the Stichting it co-owns holds 771,096,582 — a real
number where `stake_percent` must say `None`), and the reported aggregate only
when neither row is given. That is the rule for a **member of a bloc**, whose
shared rows are the group's. A filer **alone** holds both rows: SoftBank's
Alibaba 13G/A has 3,788,048 sole and 627,002,296 shared (through its
subsidiaries) — 630,790,344, its 3.3 %; the sole row alone made it 0.02 %
wherever the count was divided again. The aggregate (row 9) is the union of the
power rows and **caps that sum**: Musk's Tesla 13G/A lists its 699,580,882 shares
as sole *and* shared, voting and dispositive alike, and the sum stored twice his
holding (1,399,161,764 — 35 % of Tesla by count beside the filed 19.9 %). A sum
above the aggregate counts the same shares twice, so the aggregate is the holding;
a sum below it stands, since the aggregate may include shares the filer only
votes. Zero is not a holding: absent stays absent, because a
nil position and an unstated one are different facts.

Form 3/4 states an insider's holding exactly, and that count is now kept too —
it previously decided whether to write an edge and was then discarded.

`voting_shares` is the count behind `voting_power_pct` — row 11, the number that
percentage is computed from. It carries the same caveat as the percentage and for
the same reason: it belongs to the **group** and is repeated verbatim by every
member (Wellington's four blocks all report one aggregate), so it may be shown but
**never summed** across owners. It is `None` for a lone filer, who has no bloc —
not zero, and not its own holding restated. On a voting group's own edge it is the
one place the number is not a repetition: there it is the group's, once.

### A percent of *what*

Every 13D/G percentage is a **percent of a class**, and a company with several
classes has several denominators. Grupo Televisa's filers report 22.3% of its
"Series A Shares; Series B Shares; Dividend Preferred Shares" beside 9.7% of its
"Certificados de Participacion Ordinarios (CPOs) and Global D Shares" — different
instruments, and adding them gave the company **115.9% of itself**.

The structured XML states it as `securitiesClassTitle`; pre-2024 covers carry it
next to the issuer ("… (Title of Class of Securities)"), which
`_parse_class_title_from_text` reads. Either way it is stored as `share_class` on
the OWNS edge, and `_ownership_summary` groups by it: when the named classes
disagree, `disclosed_pct` becomes **null** and `by_class` carries a total per
security, because no single number is true.

**Both sides read it (findings item 157).** Until 2026-11-26 only the issuer
side did. The filer side (`sec_holdings.py`: what a filer owns, read from the
filer's own list) dropped the title in both of its paths — the XML's
`securitiesClassTitle` and the old cover's — and neither of its two writers
passed a class on. So an edge written by the holder's scrape had no class, the
same statement written by the issuer's scrape had one, and 946 of 4,193 13D/G
edges on dev were class-less (286 read from XML fields, 660 from cover pages; in
a sample of 60 of the XML ones every filing stated its class). Mobileye showed
it: Intel's 100 % of the **Class B** stock (the proxy table) and General
Atlantic's 1.4 %, whose 13G/A says "Class A common stock" on its cover, were
added to **101.4 %** — a class-less stake counts with the one class that is
named. With the class read, the two are different securities and no total is
shown.

**The count too (findings item 176).** The same two paths returned no share
count and no total either, until 2026-12-01: `shares` and `shares_outstanding`
came from the issuer side alone, so a holding the HOLDER's scrape wrote had a
percentage and nothing to recount it with. Of dev's 663 open 13D/G holdings of
10 % or more, 159 were such — BlackRock's 982,261 shares of MSG Rangers,
Toyota's 42,453,831 of Pony AI, SoftBank's of Symbotic — every one read from a
filing that states its rows. `sec_holdings._counts` now gives what
`sec_13dg` gives for the same filing: the shares the filer disposes of (sole
and shared for a filer alone, its own rows for a member of a bloc,
`_shares_held`), and the total the percentage is of (the one the text states,
else — in the XML — the one row 9 and row 11 imply). A statement of no position
states no count. Both writers of these rows (`run_scrape_sec_edgar`'s holdings
loop, `run_sec_holdings`) pass them on. The edge writer keeps an older count
where a write brings none (`COALESCE`), so before this a newer percentage from
the filer side could stand beside an older count from the issuer side.

**The kind of holding too (findings item 191).** Both writers passed
`ownership_type="minority"` whatever the stake, and the edge writer keeps a
real type it is given (`coherent_ownership_type` overrides only `unknown`), so
the holder's scrape turned the issuer side's word back to "minority": Nestlé's
100 % of Dreyer's, Baidu's 50.57 % of iQIYI, SoftBank's 31.3 % of Symbotic —
71 open 13D/G holdings of 20 % or more on dev. The row now carries
`derive_ownership_type(stake, form)`, what `sec_13dg` puts on the issuer side's
row for the same filing, and both writers pass it.

Titles are compared by their **component set** rather than as strings — filers
describe one security many ways (`Common Stock` vs `Common Stock, par value
$0.0001 per share`; `Series A Shares ("A Shares"), Series B Shares` vs
`Series A Shares; Series B Shares`). Where normalisation can't be sure (Televisa's
CPOs appear in both Spanish and English), it **over-splits deliberately**: an
extra bucket costs a slightly noisier breakdown, whereas a wrong merge resurrects
the bug.

### Group membership without prose

A filing group's members are structured, in two complementary places:

* **XML era:** one `reportingPersonInfo` / `coverPageHeaderReportingPersonDetails` block
  per member. 13D blocks carry CIKs; 13G blocks do not.
* **Pre-2024:** the SGML submission header lists `GROUP MEMBERS:`, one per line — read
  from `{accession}-index-headers.htm` (≈4 KB) rather than the full submission (287 KB
  for AB InBev's). Parse the raw lines: flattening whitespace first makes one match
  swallow the entire header as a single "name".
  The header gives a name and nothing else; what each member **is** comes from the same
  document's cover page for it (`sec_13dg_text._type_members_from_covers`, findings item
  185): the page whose name is the same words as the header's (`_own_cover_page` —
  capitals, punctuation and the legal form aside, never the nearest page) and the type
  in its last row. Before, the shape of the name decided, and 'SANDS FAMILY FOUNDATION'
  and 'VOLKSWAGEN AKTIENGESELLSCHAFT' were Persons. 92 of the 105 header members behind
  dev's groups have such a page; the others keep no code and the name decides — Mechel's
  'JSC COALMETBANK', 'YAKUTUGOL JSHC' and 'METHOL OOO' among them, whose pages write the
  name after the I.R.S. line (findings item 190).

Both are returned as `group_members` and **not written to the graph**: membership is not
ownership, and the SGML names carry no CIK, so persisting them would mint duplicate
low-confidence nodes beside the ones their own filings already created.

**The limitation:** a filer who files alone and disclaims group membership appears in
neither source. Altria's AB InBev schedule is the example — it names its counterparties
(BEVCO and the Stichting) only in Item 6 prose. So the structured data gives the
families' side of that bloc completely and Altria's side not at all.

### Finding filings for a company

The EDGAR company browse endpoint with `output=atom` returns an Atom XML feed of
the SC filings where a given company is the **subject/issuer — or the filer**:

```
GET https://www.sec.gov/cgi-bin/browse-edgar
    ?action=getcompany
    &CIK={issuer_cik}
    &type=SC
    &owner=include
    &start={0, 100, 200, …}
    &count=100
    &output=atom
```

**`count` must be one of EDGAR's own page sizes** — 10, 20, 30, 40, 50, 60, 70,
80, 90, 100 or 500. Until November 2026 the endpoint took any number; since then
anything else is answered with HTTP 400 ("Invalid count, Received: 5, Count must
be one of: …"), for a name query and a CIK query alike. The two name searches
sent 5 — the number of candidates they use — and the 2026-11-21 rebuild lost
all 540 of them: Petrobras' SEC part and the SEC identity of seven Wikidata
persons (findings item 132). No caller writes the number into its request any
more: it says how many entries it uses, `browse_count` asks for the smallest
accepted page that holds them, and the caller cuts the answer to its own number
(five registrants for a filtered company pass, twenty for the type-free one,
`MAX_PERSON_CANDIDATES` for a person).

The `owner=include` parameter is critical — without it, EDGAR only returns
filings made BY the company, not filings ABOUT it. With it, the feed holds both,
and the company's own (outbound) filings are dropped by their accession prefix.

**The feed is read page by page** (`_ownership_feed_entries`, findings item 49).
A page holds at most 100 entries, and a bank or asset manager files SC 13s
itself: Bank of America's first page was 98 of its own filings to 2 about it and
reached back nine months; JPMorgan 98/2, Goldman and BlackRock 100/0. Reading
one page made the holder list depend on how much the company itself had filed
lately: three outbound filings on 2026-11-03 pushed Vanguard Group's 13G/A of
2026-01-30 to position 101, and the closed holding it carried vanished between
two rebuilds. The next page is fetched lazily, only while the last one was full
and fewer than `limit` holders are in, up to `OWNERSHIP_FEED_MAX_PAGES` (10).
Filings opened stay within `OWNERSHIP_MAX_OPENED` (100) — the most one page could
cost before — because a filer whose own SC 13s go in under a filing agent's
accession prefix (Berkshire, 100 of 100) looks inbound and is dropped only once
opened. A failed later page keeps what was read and marks the owners section
partial. Live 2026-11-04: Bank of America 3 holders (Vanguard Group 8.91 % closed
2026-03-13, Berkshire 7.94 %, Vanguard Capital Management 6.59 %) for 4 feed and
~100 document requests; JPMorgan 3 holders for 10 pages.

The feed is returned most-recent-first, which enables deduplication: process
entries in order and skip any investor already seen (SC 13G/A amendments share
the same investor but have different accession numbers).

**A filing reporting nothing is an exit, not a 0% holding.** When every power row
and the class percentage are zero, the filer has dropped below the 5% threshold —
the CIK is recorded in `closed_since` and deliberately *not* marked as seen, so
that investor's next (older) filing is still read and emitted with `until` set to
the zero filing's date. The position stays in the timeline instead of appearing as
a live "owns 0.0%" edge, and instead of vanishing as if it had never existed.

The Vanguard Group's January-2026 internal realignment is what surfaced this: its
subsidiaries now report beneficial ownership separately, so the parent files
amendments reporting 0 for every row, and eighteen of those went into the graph as
live 0.0% holdings. `fetch_filer_holdings` (the filer side) had always read a zero
this way; `fetch_ownership_filings` (the issuer side) never did — the same fact,
two code paths, one of them taught.

The test is `not pct and not voting`, not `not pct` alone: a 13D group member can
hold nothing individually while voting a real bloc (BRC reports a null stake beside
the Stichting's 52.3%), and reading that as an exit would delete the voting group.

**A holding below the precision floor has no percentage, not a zero one.** Every
stake is `shares / shares_outstanding` rounded to four decimals, and a real holding
can round to `0.0`: six Apple directors hold 1,139 shares each, which is 0.0000076%
of ~15bn. Stored as `0.0` that says "owns nothing" — false, and indistinguishable
from the exit above. `_pct_of` returns None in that case and the share count carries
the fact instead; `unknown_owners` in the ownership summary already accounts for
owners whose share cannot be put in a number. A genuine zero (nothing held) still
returns `0.0`, or the exit rule would stop firing. All three places that divided
shares by shares-outstanding now share that helper — they used to round
independently, which is the sibling-path shape this scraper keeps paying for.

### Key XML namespace gotcha

The Atom feed uses `xmlns="http://www.w3.org/2005/Atom"` as the **default**
namespace. Python's `xml.etree.ElementTree` requires all element lookups to use
the explicit namespace — including the inner elements of `<content type="text/xml">`,
which also inherit the Atom namespace even though they look like plain XML:

```python
ns = {"a": "http://www.w3.org/2005/Atom"}
content.find("a:filing-href", ns)   # correct
content.find("filing-href")          # always returns None
```

### The filing agent problem

The leading 10 digits of an EDGAR accession number are the **submitter's CIK**,
not necessarily the investor's CIK. Large investors routinely use filing agents
(Toppan Merrill, Donnelley, etc.) to submit their EDGAR documents. In those
cases the accession number starts with the agent's CIK, not the investor's.

Example: Bezos's SC 13G/A for Amazon has accession `0001104659-24-115906`.
CIK `0001104659` belongs to Toppan Merrill, not Bezos.

**Solution:** Fetch each filing's index page (the `filing-href` URL from the
Atom feed) and parse the HTML to find the `(Filed by)` section:

```html
<span class="companyName">BEZOS JEFFREY P (Filed by)
  CIK: <a href="...CIK=0001043298...">0001043298</a>
</span>
```

This reliably gives both the investor name and their real CIK.

### The wrong-subject problem (issuer verification)

On the structured path this is `_xml_issuer_matches`, and it is **two tiers**: reject only
when the stated `issuerCIK` differs from the company *and* the name fails token matching.
Neither alone is safe. The CIK is typed by the filer's agent — the same keyboard that
produced the Embraer mis-file — while the name can be years stale (Wellington's filing
carries the correct Nasdaq CIK beside "The NASDAQ OMX Group, Inc."), and a rename can
leave no shared token at all (a filing saying "Google Inc." against a company we know as
"Alphabet"). A filing that yields neither parsed XML nor a checkable cover page is
**dropped**, not admitted: on a modern index page there is no `SC 13`-typed `.htm` for the
legacy regex to find, so admitting the unverifiable would reopen the hole this closed.


The filing agent problem has an uglier sibling: **the metadata can name the
wrong company entirely.** A company's browse feed and submissions JSON list
filings it is *involved in* — including filings it FILED about a different
issuer. Worse, the agent can mis-fill the SGML header: Embraer's SC 13D/A about
**Eve Holding** carried `SUBJECT COMPANY: EMBRAER S.A.` in the header, so the
index page, the SGML header and the accession prefix all pointed at the wrong
company. The graph gained "Embraer Aircraft Holding owns 83% of Embraer"; the
real statement was 83% of Eve Holding. The company also appeared in its own
executive list as a "Director" via its Form 4s about Eve.

**Solution — verify against the document, not the metadata:**

* **SC 13D/G:** the cover page's `Xxx (Name of Issuer)` line is the only field
  on the filing that reliably states whose shares are reported. It is parsed
  from the primary document (fetched for every accepted filing — this also
  yields stake % and reporter type for all rows, not just the former top five)
  and compared by significant-token overlap against **every name the CIK has
  filed under** (current + EDGAR `formerNames` — a rename keeps the CIK, and a
  scrape of "Meta Platforms" must not throw away a cover saying "Facebook,
  Inc"). Tokens are diacritic-folded ("Nestlé" ≡ "Nestle") and legal-form noise
  (`S.A.`, `Inc`, `NV`, …) carries no identity. Only a *positive mismatch*
  rejects: an unparseable cover keeps the filing, and so does a name list with
  no identity left after noise removal.
* **Form 3/4:** exact, no fuzz — the XML states `issuer/issuerCik`, which is
  compared numerically (padding-proof) to the scraped CIK.

### Beneficial ownership is not a shareholding

SEC "beneficial ownership" is about **power, not property**: you beneficially
own a share if you can vote it *or* dispose of it. Members of a voting group
must each report the **whole group's** shares, so summing row-13 percentages
across the members counts the same shares once per member.

AB InBev summed to **109.9%** that way. Altria's SC 13D/A cover decomposes it:

```
Sole Voting Power                  0
Shared Voting Power    1,020,598,157   <- the Voting Agreement bloc
Sole Dispositive Power   159,121,937   <- what Altria can actually sell
Shared Dispositive Power           0
Percent of Class (row 13)     51.7%    <- the bloc, not Altria's stake
```

The bloc is Altria + Bevco (Santo Domingo family) + Stichting AB InBev (the
founding families, owned jointly by BRC and EPS). Their real holdings —
159,121,937 + 102,862,718 + 758,613,502 — sum to exactly the 1,020,598,157 all
three report.

`_own_stake_and_voting` therefore splits the cover into two numbers:

| cover shape | `stake_percent` | `voting_power_pct` |
|---|---|---|
| sole dispositive ≥ shared voting (lone filer) | row 13, unchanged | `None` |
| 0 < sole dispositive < shared voting (group member) | sole dispositive ÷ shares outstanding | row 13 (the bloc) |
| sole dispositive = 0 (holds only jointly) | `None` | row 13 |
| denominator not stated | `None` | row 13 |
| **lone 13D filer** with sole dispositive > 0 and shared voting > sole + shared dispositive | (sole + shared dispositive) ÷ shares outstanding | row 13 (the bloc) |

"Group member" means **co-filers on a 13D**. A 13G is passive by definition, so
several reporting persons on one are a fund family or a parent with its
subsidiaries — Berkshire Hathaway + Buffett + National Indemnity on Activision,
Sequoia's four funds on LinkedIn — each holding the shares it reports, and the
filer keeps row 13 as its stake with no bloc (`_co_filers_form_a_bloc`). Before
this rule the text path assumed every filer might be in a group, and seven of the
eleven pre-2024 13G rows on dev read "stake unknown, bloc X%".

**A party to a voting agreement can file alone.** Altria's 2025 13D/A is a
structured filing with ONE reporting person, so by the co-filer test it read as
a lone custodian, and row 13's 51.9 % made Altria AB InBev's majority owner.
What gives it away is the shape: a custodian can sell nothing alone (sole
dispositive 0) or votes no more than it disposes of, while Altria owns
159,121,937 shares outright and votes 1,020,598,157. Votes beyond everything a
filer can dispose of are somebody else's shares, so they are voting power and
never stake: Altria 8.1 %, voting 51.9 %.

Two deliberate `None`s. A purely joint holder like BRC — which can dispose of
nothing alone, its shares sitting in the Stichting it co-owns with EPS — would
read as "owns nothing" if given 0.0, the opposite of the truth. And keeping the
bloc figure as a stake when the denominator is unknown is precisely what
produced the >100% sums. Unknown is stated as unknown; `unknown_owners` in the
ownership summary already accounts for it.

**Consequence to expect:** a company controlled through a bloc will show a
*lower* disclosed total than before, not a higher one — AB InBev goes from an
impossible 109.9% to a conservative 13.95%, with the 51.7% bloc shown as voting
power. Attributing the group's holding to its members individually needs the
group modelled as a group; see the voting-group note in `deduplication.md`.

### Dates for time travel — start, end, and which period

The scrape reads each holder's **newest** filing (`fetch_ownership_filings`
keeps one per investor), so that filing cannot say when the holding began:
- **An original schedule** (no `/A`) is due within days of crossing 5 %, so its
  date of event (else its file date) is a **stated start**.
- **An amendment** only proves the position existed by then:
  `since_basis = 'amendment'`, a lower bound. Its date written as a stated
  start made a holder since 2005, first scraped in 2026, "since 2026" — absent
  from every earlier year. Starts are combined on every re-read (earliest
  wins), so a later read that finds the original moves it earlier.
- **Form 3/4 holdings** state what is held *as of* the report: no start at all.

**An exit** is a stated 0 % (XML `0`, or "0%" on an HTML cover) and is dated by
the **oldest** zero newer than the holding — the day it ended, by its date of
event — not a later repeat. **A cover whose percentage cannot be read is not an
exit**: it is skipped and the holder's older readable filing is used (before,
`not pct` closed live holdings whenever a cover defeated the parser).

**A last report is not an exit either.** A 13G/A below 5 % ticks Item 5, "Ownership of
5 Percent or Less of a Class": the holder has ceased to own more than 5 % and files
nothing more — it states a holding and does not say it sold. The reader keeps the
holding open with its stated stake and the writer dims it from that day,
`stale_reason = final_report` (`sec_writer._upsert_owns_sec(final_report=…)`), with the
filing as `stale_source_url`; a later report that is not final clears all four stale
fields. Read from the XML box (`item5/classOwnership5PercentOrLess = Y`); on a 13D,
Item 5(e)'s free-text day of ceasing (`date5PercentOwnership` — "Not applicable." while
it has not, even at 4.4 %); on a pre-2024 text cover, the box after "check the
following" (`[X]`, `☒`, `x .`, Wingdings' `ý`/`þ`) or the fact stated outright (T. Rowe
Price: "This statement is being filed to report the fact that … has ceased"). The box
decides, never the percentage: Citadel's 13G/A of 2020 on Tesla says 4.2 % with an
empty `[_]`, Columbia Wanger's of 2015 ticks it at 5.0 %, and the stored stake is
re-divided by the issuer's newest count (`denominator_date`), so a stored 4.9 % may be
a filing's 5.1 %. The day is the 13D's stated one, else the cover's date of event, else
the filing date. Before 2026-11-01 only a 0 % ended anything, and dev showed 578 open
13D/G holdings under 5 % — BlackRock, Inc. → Tesla 4.96 % (13G/A 2026-10-27, Item 5
ticked as of 2026-09-30) as a current owner; 22 of 22 sampled covers agree with their
box (findings item 35).

**Closing touches one period**: the ended edge already carrying this end (a
re-read), else the open one — never one that began after the end, whether SEC's
own or another source's shared edge. An 8-K or "Former …" Form 4 departure
closes only a seat that began on or before it (a 2022 departure no longer
closes a seat someone returned to in 2024). A **detach** takes the start from
the claims that remain instead of keeping SEC's withdrawn one as stated.

**Exhibit 21 drops** (`mark_ex21_stale`): a subsidiary the newer list no longer
names is flagged `stale` (dimmed), never closed — an exhibit may omit
insignificant subsidiaries, and silence is not an end date.

### The share of the whole company

The percentages above are each a percentage of ONE class, and at a company
with two classes they do not add up (findings item 176). A founder or sponsor
holds the second class and states "X % of Class A, assuming the conversion"
of that holder's own shares alone (Rule 13d-3(d)(1)); the ordinary holders
state theirs of the Class A actually outstanding. Smith Douglas Homes: Thomas
Bradbury 81.2 % and Gregory Bennett 32.4 % of Class A on their 13Gs — 113.6 %
between two people — beside Conifer's 15.0 %. Four companies on dev stood
over 100 % for this reason alone (Infinity Natural Resources 162.9, Smith
Douglas 154.2, Symbotic 138.8, NET Power 108.2), and the filed number
misstates the small holders too: Conifer's 15.0 % of Class A is 2.7 % of the
company.

What adds up is the count. `app/scraper/company_share.py` divides a holding's
`shares` by every ordinary share the issuer states on the cover of its newest
10-Q/10-K (`sec_shares`, per class) and stores the result beside the filed
percentage: **`company_percent`**, **`company_shares`** (the denominator) and
**`company_as_of`** (the cover's date). `stake_percent` is the source's
statement and is not touched. Bradbury: 38,192,307 of 50,808,158 = 75.2 %;
Bennett 8.4 %; Conifer 2.7 %.

It is derived, so it is written only where it can be trusted:

| Condition | Why | The case |
|---|---|---|
| the issuer states two or more classes of ordinary shares | with one class the filed percentage already is the share of the company | — |
| preferred and other classes are not in the denominator | they are not shares of the same company in the same sense | Pagaya's Series A preferred; Inter & Co's preference shares leave one ordinary class, nothing is written |
| not a 20-F filer | its holders count depositary shares, the cover counts shares | — |
| the holding has a count | nothing to divide | a table row that states only a percentage |
| the holding's base lies between its class's count and all classes' (× 2 either way) | a count from before a split is not today's shares | Pagaya's founders, filed 2022 and 2023 on a base of about 680 million shares against 84 million today: 152–179 % without it; Carvana's holders of early 2026, on a base a fifth of today's |
| the holding is not stale | an old statement is where a split hides that the base does not show | SB Management's 2,700,000 shares of the shell Better Home merged into (2021) read 14.2 % |
| the classes trade at about the same price | one share of each must be the same share of the company | Berkshire Hathaway: Class A is 1,500 Class B — its 13F holders' positions price them at $747,005 and $498, and no holding of it gets a value |

The base is the holding's own `shares_outstanding`, or what its count and
percentage imply. The price test uses the holdings that state a count and a
market value (13F positions); an issuer without such positions in the graph is
taken to have equal classes — a class that converts at another ratio than one
for one and has no priced position in the graph is not seen, and there the
error is that class's share of the whole.

**`manage.py mark-company-shares`** is the pass, the last step of the
`after-scrapes` finishing profile. It asks EDGAR for the share counts of every
issuer one of whose open holdings names a lettered class ("Class A", a 13F
table's "CL A") — the concept API first and, since that names no class, the
cover — sets the three properties and clears them where the conditions stopped
holding. The SEC edge writer clears them with every rewrite of a holding, so a
value never outlives the count it was computed from; until the pass runs again
such a holding has none. On dev (2026-12-02, dry run): 222 issuers asked, 103
with several ordinary classes, 1 of unequal weight, 556 holdings set.

**Who reads it.** `app/stake_views.py` — the two readings behind the app's
"Ownership / Voting power" switch (findings item 176). Every holding the
profile, a person's profile and the subsidiary tree serve carries
`relationship.views`:

| Reading | Its percentage | `basis` |
|---|---|---|
| `ownership` | `company_percent`; else the filed `stake_percent` | `company` / `filed` |
| `voting` | the stated `voting_power_pct`; for an issuer with ONE class the ownership percentage (one share, one vote); for an issuer with several classes and nothing stated: none | `stated` / `ownership` / none |

each with the ownership `type` that percentage makes — the edge's own where
the number is the filed one, the thresholds' otherwise (Gregory Bennett is
"controlling" on his filed 32.4 % and a minority holder on the 8.4 % he owns
and the 10 % he votes). Whether the issuer has several classes is on its node
(`share_classes`, written by `mark-company-shares` for every issuer it asks,
Berkshire included), so a holder's own page knows it for a holding that got no
company-wide share.

The profile's `ownership` summary keeps its top level — what the filings add
up to, read by every client before the switch — and carries the same summary
per reading under `views`, computed by the same rules (stale holdings, an
owner looked through, shares counted in another's row):

* **ownership**: company-wide shares are one denominator whatever class each
  holder holds, and add up. A holder with only a filed class percentage beside
  them is another denominator: the reading then has no total (`multi_class`),
  as the filed sum never had one for such a company.
* **voting**: stated voting powers add up; a holder without a number makes the
  reading partial (`unknown_owners`, no free float). A bloc's figure on a
  member's stake-less holding is shown and never added — the group's own
  holding carries it into the sum.

On a past date (`as_of`) the ownership reading is the filed percentage of that
day: `company_percent` is today's count over today's shares.

The rebuild kit's over-100 list follows the ownership reading since
2026-12-03: Smith Douglas Homes, Infinity Natural Resources, Symbotic and NET
Power stood on it for their filed class percentages alone.

**The voting power beside it.** The share of the company says what a holder
owns; how much of the vote the holder controls is another number, and at
these companies a very different one — the founders' class usually carries
ten votes a share. No 13D/G of a lone holder states it. The issuer's own
ownership table does, in its "voting power" column: Thomas Bradbury 88 %,
Gregory Bennett 10 % of Smith Douglas Homes; Dylan Field 48.5 % of Figma, of
which he owns about a tenth.

The table pass used to throw that figure away for exactly these holders: a
row whose holder has a 13D/G of its own is `covered` — rightly for the stake,
which the holder's statement gives with its count and date — and nothing of
the row was kept. Since 2026-12-02 `sec_writer.write_table_voting_power`
keeps the one number only the issuer states: a table claim of the voting
power alone (the table's form as filing type, no stake — `proxy_write`'s
claim, findings item 46) and `voting_power_pct` on the holder's open holding.
The stake, its class and its form stay the statement's.

Only where it is unambiguous: a row the pass pinned to one owner (the map
`mark_counted_in` uses), an open SEC holding with a stake of its own, and no
voting figure from the holder's own statement — a member of a bloc and a lone
party to a voting agreement carry the bloc's percentage there, and keep it. A
holding written from the table has the column already. A row that shares
its block with another row (`_shared_blocks`: the same percent of the same
class on rows adding up past 100 %) is still not written, but it is pinned
like a covered row when its name is that of exactly one statement holder
(`_pin_to_statement`, findings item 199): Smith Douglas Homes' table lists
Founder Fund and Thomas Bradbury at 90 % of Class B and 88 % of the votes,
Workday's Aneel Bhusri and David Duffield at 99 % and 69 % each — until then
those rows were dropped before the pin, and Bradbury's and Duffield's
holdings got no voting power. The SEC writer sets
the statement's own figure (none) with every rewrite; the table pass runs
after the scrapes and puts the table's back.

A row named for a holder "and affiliates" ("and its affiliates", "together with
its subsidiaries", "and certain of its affiliates") is that holder's own: its
13D/G already reports the holding with its subsidiaries. `_same_holder` compares
the names without that tail (`_without_affiliates`, findings item 203): Workday's
2026 proxy lists "BlackRock, Inc. and affiliates" at 9 % of Class A and 3 % of the
votes, and "The Vanguard Group, Inc. and affiliates" at 12 % and 4 %; neither row
was pinned, so neither holding got its voting power. A name that has "and" or "&"
in it (Capital Research and Management, Johnson & Johnson, Dodge & Cox) keeps it —
only the tail naming affiliates, subsidiaries or related entities goes.

Measured on dev before the change: of the 380 large holders (5 % or more, not
stale) of the 95 companies with several share classes, 9 had a voting power;
56 of their 91 proxy tables have the column, and it gives about 115 of the
380 a figure. The other two thirds — mostly fund managers the table does not
name or names without a voting percentage — have none, and nothing is
estimated for them: the votes per share of each class are not read.

### Parsing stake percentages

The primary filing document (linked from the index page's document table) contains
the SC 13D/13G cover page. Item 13 states the ownership percentage in a
standardised sentence:

```
PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 9    7.46%
```

Three complications:

1. **HTML encoding** — many filings are HTML with `&nbsp;` between words,
   which breaks naive whitespace-based regex. Strip HTML tags and decode
   entities with `html.unescape()` before matching.

2. **Digits in context** — patterns like `[^\d%]{0,300}?` to span from the
   label to the value fail when "ROW 9" appears in between (the digit 9 stops
   the match). Use `.{0,300}?` or match the exact standard phrase instead.

3. **File formats** — some filings (e.g. older BlackRock submissions) use plain
   `.txt` instead of `.htm`. The document table regex must accept both extensions.

4. **Joint filings** — a schedule filed by several reporting persons carries one
   cover page per person, back to back, and every per-person parser (Item 8 type,
   Item 13 percentage, the power rows, the aggregate) takes the *first* match in
   the document. Embraer's 2009 13G has Júlio Bozano (IN, 10.4%) on page one and
   his holding company Cia. Bozano (CO, 9.2%) on page two; the filer of record is
   Cia. Bozano, which was minted as a **Person owning 10.4%**. `_cover_page_for`
   cuts the plain text at each "Name of Reporting Person" row and hands the parsers
   the page whose header names the filer; the shared header (issuer, class title)
   and the outstanding-shares footnote are still read from the whole document.
   A lone filer's document is returned whole, so the common case is unchanged.
   The page's name is read by `_page_name`, also for `_cover_page_names` and
   `_own_cover_page`. Most cover pages before about 2015 put the I.R.S. line
   *between* the label and the name ("NAME OF REPORTING PERSON S.S. OR I.R.S.
   IDENTIFICATION NO. OF ABOVE PERSON Donald A. Yacktman"). Cut at that line,
   every name read empty, no page was recognised and the filer was read with
   page one's numbers (findings item 190): Yacktman Asset Management Co. got
   Donald Yacktman's 8.3 % and IN instead of its own 7.3 % and IA, and GAMCO
   Investors got a subsidiary's 3.68 % of Lennar where its own page says 0.00 %.
   The line is now skipped when it comes first, and the name ends at what the
   filer writes after it: a rule of dashes or underscores, a tax number ("EIN
   #84-0765359", "I.D. No. 13-4044523", "(13-3669571)", "161241537"), a defined
   short name ("(“PIP V”)") or row 2 under any number. In 1,577 of dev's
   cover-read filings this changed the numbers or type of 49 filers and
   recognised 562 more reporting persons.
   Co-filers without their own EDGAR filer CIK (Júlio has none — only Cia. Bozano
   is in the SGML `FILED BY` block) are still not written to the graph.

5. **Zero in words, and empty cells** — old covers write a nil row as `NONE`,
   `-0-` or `—0—`, and some leave the cell empty or say "See Row 6 above". The
   row parser skipped those and took the next digits it met, which are the *next
   row's number*: Berkshire's Activision 13G stored 8 shares, Citadel's Tesla 13G
   6. `_parse_power_rows` now reads the zero words as 0, treats digits that are
   immediately followed by a row label as an empty cell, and resolves "See Row N"
   by the label that follows N on that cover (13D and 13G number rows differently).
6. **The percentage typed into the power rows** — MUFG's 13D/A on Morgan Stanley
   (0001193125-26-304251, structured XML) has `24.12` in its sole voting and
   dispositive rows beside an aggregate of 380,511,118 and a percent of 24.12;
   the rows were read as 24 shares and the holding stored 24 (findings item 192).
   `_shares_held` takes the statement's percent and reads a row that is that
   percent's whole number, more than a hundred times below the aggregate, as not
   given (`_is_the_percent`) — the aggregate counts then. All three readers pass
   it: the XML and the cover text on the issuer side, `_counts` on the filer side.
   A row equal to the percent with no aggregate to compare (UBS's "5" on Baidu,
   2009) or with an aggregate as small (Microsoft's 100 shares of Greenfield
   Online after the merger) is kept.

Winning pattern that handles the first three:

```python
r'percent\s+of\s+class\s+represented\s+by\s+amount\s+in\s+row\s+\d+\s+(\d{1,2}\.?\d*)\s*%'
```

---

### A parent's newer statement ends its subsidiary's

A parent holding company files for the shares its subsidiaries hold (cover type
HC), so a group's statement can come from another filer than its last one. A newer
13D/G replaces only the same filer's older one, though — the writer keys a holding by
its owner node — and BlackRock's 2024 holding reorganisation drew two owners:
CIK 0001364742, the parent until then (EDGAR renamed it **BlackRock Finance, Inc.**
on 2024-09-26), reported DaVita on 2024-01-31 at 5.2 %; the new parent **BlackRock,
Inc.** (CIK 0002012383), whose Exhibit 21 lists the old one, reported it on
2025-04-25 at 5.58 %. DaVita listed both, and so did 32 companies on dev (findings
item 34, 2026-11-01).

`sec_writer.close_reported_by_parent` ends the subsidiary's holding when its parent —
an open **controlling** edge to it (Exhibit 21 / 8.1, GLEIF) — has a 13D/G about the
same company filed **after** the subsidiary's: on the parent's `since` when that lies
after the subsidiary's statement (its first report), else on the parent's filing day,
with `until_reason = reported_by_parent` and no stale mark. The subsidiary's claim
stays — it did say it. Left open:

- a statement the subsidiary filed after the parent's — Vanguard Capital Management's
  of 2026-04 after the Vanguard Group's 0 % of 2026-03 (the disaggregated filer is
  the current word);
- one of the same day — a joint schedule naming both (Berkshire and National
  Indemnity on Chevron);
- a minority stake in the filer, or a link that has ended — no group;
- a 13F: another rulebook, not compared (BlackRock, Inc.'s 13F on Berkshire beside
  the old parent's 13G/A of 2024 stays a pair).

It runs after every scrape that writes either side — a company's owners and the
companies it reports (`_write_sec_edgar`), a filer's holdings (`run_sec_holdings`),
and an Exhibit 21 run for every parent it wrote (the list can be read after both
statements), and the table pass for each issuer it writes statements for
(`read_table_and_close`, before the table's rows are pinned to their holders; counted
`by_parent` and said per issuer — findings item 211: EDGAR's index of an issuer's
13D/G filers still names the old BlackRock "BlackRock Inc.", which matches the
table's "BlackRock, Inc.", so the pass wrote the old parent's statement beside the
new one's at 146 companies, after the rule had run) — and over the whole graph with
`manage.py close-reported-by-parent`, which a rebuild's step 7 runs after the table
pass. A
re-read of the subsidiary's old filing updates the closed spell rather than drawing
an open twin (`_RULE_CLOSED`, as for the dissolution rule), and the rule closes it
again. The 16 dev companies only the old filer reports on (Apple, Microsoft,
Alphabet …, all January–February 2024; BlackRock has filed nothing on them since)
keep its statement: it is the group's latest word, under the CIK's current name.

### When the shares ceased to exist — a merger's 25-NSE, a takeover's Form 15

A 13D/G statement is the holder's word until a newer one replaces it — and after a
takeover nobody files again: the shares are gone and the duty to file ended with the
registration. Silence proves nothing either way (Roche's 100 % of Foundation Medicine,
2018, is still true), so the graph kept every such statement live: SoftBank's 83.8 %
of Sprint (13D/A 2020-02-21) after Sprint merged into T-Mobile on 2020-04-01,
LinkedIn's holders after Microsoft's 2016 takeover, NV Energy's after Berkshire
Hathaway Energy's (findings item 99, 2026-11-10).

The end is on the **issuer's** own EDGAR list (`app/scraper/sec_class_end.py`):

- a **Form 25-NSE under Rule 12d2-2(a)** — the exchange removed the class because it
  was redeemed, retired or exchanged into other securities (Sprint: "Common Stock",
  12d2-2(a)(3), 2020-04-01). A removal under 12d2-2(b) — the listing rules — is no
  end: the stock trades on over the counter. The class and the rule are read from
  the form's `primary_doc.xml` (`descriptionClassSecurity`, `ruleProvision`).
- a **Form 15 for an equity class with at most two holders of record** — the acquirer
  and the depository are all that is left (Foundation Medicine 2018 "Two", Dreyer's
  2006 "-0-", Sprint 2020 "one"). "Fewer than 300" (Texaco 2001) is a company going
  dark — the shares still exist — and is no end.

The form must name the voting equity: common or ordinary shares, ADSs, LP units. A
form for notes, preferred stock, warrants, plan interests or a SPAC's units (a share
and a warrant, split into their parts) says nothing about the common stock — Sprint's
2013 Form 15 covered one note issue, WesBanco's of 2025 a preferred series.
The class is the text between the cover's address caption — "(Address … of
registrant's principal executive offices)" — and "(Title of each class …"
(`form15_fields`). Some filers type "officers)" or "office)": PartnerRe's 2016
Form 15 read "0888 (Address, including zip code, … executive officers) Common
Shares, $ 1.00 par value" as its class until the caption's end was matched in all
three spellings (findings item 206).

Two guards keep a class end that is no end of the holdings:

- **a successor issuer** — an 8-K12B / 8-K12G3 within 30 days: a successor took the
  class over. ONEOK's 2026 holding-company reorganisation converted every share 1:1
  (the holders keep their stakes); Sirius XM's 2024 merger with Liberty ran through
  one too. The forms cannot tell those apart, so neither ends here — the issuer's own
  proxy table can (findings item 86).
- **still a 13D/G subject** — a new 13D or 13G on the issuer filed after the end, or an
  amendment more than 60 days after it and after the next February 20 (the annual
  13G/A — the holders' exits — is due by February 14): its shares are still held. A multi-class issuer that retired
  one class (Constellation Brands' Class B, 2022; Liberty Media's Braves tracking
  stock, 2023).

A fund trust — it files N-CEN / N-CSR / N-PORT — is skipped: a 25-NSE retires one of
its hundreds of series (iShares Trust, 2026), and a statement does not say which. A
Form 25 the issuer files itself is a voluntary withdrawal (an exchange switch) and is
not read.

`sec_writer.close_at_class_end` then closes every open SEC 13D/G statement on the
issuer filed **before** the end, on the end's day, `until_reason = class_ended`,
`until_source_url` the form's index page, no stale mark. Kept: a statement filed after
the end, and one stating at least 99.5 % — one holder of the whole class is what a
takeover leaves, so that statement is the acquirer's (Roche, Nestlé on Dreyer's, LVMH
on Belmond). An acquirer's **earlier, partial** statement does end — eBay's 28.1 % of
PayPal (13D 2002-07), Matthews' 61.5 % of Schawk (2014): the figure it stated ended
with the class, and the whole holding is the acquirer's Exhibit 21's or GLEIF's to
state. Keeping "a 13D filed shortly before" instead was measured and rejected: it kept
SoftBank on Sprint, Lennar on Doma, Occidental on Lyondell — holders that were not the
buyer. A 13F is another rulebook and is not touched; the claim stays (the filer did
say it).

It runs in the company scrape for the company itself (`_write_sec_edgar`, from its own
list: one submissions request plus one per Form 15 / 25) and over the whole graph with
`manage.py close-ended-classes` — every company with a CIK that open 13D/G holdings
point at, since a filer's own scrape (BlackRock's, SoftBank's) writes into companies
nobody scrapes. The command reads EDGAR, so it needs the scraper flags; the rebuild's
step 7 runs it with them on. A re-read of an old filing updates the closed spell
(`_RULE_CLOSED`), and the rule closes it again.

**After the table pass, and its holdings too (findings item 194).** The whole-graph
pass ran BEFORE the ownership-table pass, and the table pass reads only companies with
an open holding. Personalis filed its 25-NSE on 2026-12-01: the class-end pass closed
the one holding left, the table pass skipped Personalis, and the eight holders it had
written from the statements the day before (BlackRock, Merck, Lightspeed's group …)
were never written — gone, not closed; Ensco's five the same. The table pass runs first
now (`app/finishing.py`, with a rule that keeps the order), and a class end closes a
holding read from the issuer's ownership table as it closes a 13D/G's
(`_ends_with_its_class`): the shares the table counted ceased with the class.

Guard on dev (read-only, 2026-11-10, every write intercepted): of the open 13D/G
holdings on 1,083 issuers, **161 on 125 issuers end** — Sprint (SoftBank), LinkedIn
(12 holders), NV Energy (14), PayPal (eBay), Schawk (Matthews) … Three drafts were
measured before this one: keying the acquirer on "a 13D within a year" (rejected,
above); a 60-day grace alone, which kept Akero, Eventbrite and Lumos — taken over,
their holders' annual 13G/A exits filed in February; and the grace without the
fund-trust and new-statement checks, which closed holders of iShares Trust when one
ETF series was retired. Sirius XM's old statements are not among the ends (its 2024
Form 15 sits beside its successor registration) — that is item 86's case.

### When the issuer's own table no longer names the holder

A class that ceased is one end; the other is the issuer saying who its 5 % holders
are. Every proxy statement (DEF 14A — or a 10-K/A whose Part III stands in for it)
carries the "Security Ownership of Certain Beneficial Owners and Management" table,
which lists every holder of more than 5 %. Sirius XM's 2026 proxy names Berkshire
Hathaway (37.1 %), John C. Malone (6.6 %) and Vanguard (5.4 %) — and the graph still
summed Apollo's 16.16 % (13D/A 2003), CNA's 5.6 % (13G 2001), Loral's, Blackstone's and
the two Liberty statements of 2009/2012 filed under CIKs since renamed Old QVC Group and
Starz Acquisition: 213.6 % in all (findings item 99). Sirius XM's own 2024 Form 15 sits
beside its successor registration, so the class-end rule above rightly leaves it alone;
the table is the evidence.

`sec_writer.close_absent_from_table` closes every open SEC 13D/G statement on the
issuer that

- states 5 % or more, or no percent (one stating less the table cannot contradict);
- was filed at least 60 days before the table's filing (the table speaks as of its
  record date, weeks earlier — a statement filed since is not judged by it);
- names a holder the table lists under none of its names.

on the table filing's date, `until_reason = not_in_issuer_table`, `until_source_url`
the filing. The date is an upper bound: the holder may have dropped below 5 % long
before; the timeline says so. Only when the table lists a 5 % holder who holds no role
at the issuer: a filing whose 5 % section the reader did not find is no evidence, and
neither is a table of the company's own directors and officers — Berkshire's proxy
lists Buffett and its board, not the funds that hold its Class B stock (BlackRock's
13G/A of 8 % would have closed).

The names are where it can go wrong — a missed match would end a true holding, a wrong
one only keeps a statement open, so the matching is generous: one distinctive word
shared with any name in the table ("BUFFETT WARREN E" ~ "Warren E. Buffett";
"VANGUARD GROUP INC" ~ "The Vanguard Group"; Bank of America's one-cell "Warren E.
Buffett/Berkshire Hathaway Inc."; Lennar's Miller family group — MP Alpha, the Miller
Charitable Fund — ~ "Stuart Miller", 70.2 % of the votes), after cutting a cell's
footnote marks ("BlackRock, Inc. 3"), "and affiliated entities" and "c/o …". Words
that name no one in particular (Inc, Group, Capital, Management, Partners, Trust …)
do not count. A holder
is looked for under its own names (name, aliases, former names), its controlling
parents' (National Indemnity under Berkshire) and — read only for a statement about to
close, one request each — every **reporting person its statement's cover pages name**:
a proxy lists a group by its controlling person ("Warren E. Buffett and affiliated
entities" for Berkshire's 13G/A on Occidental). Rejected on the way: the people holding
a role at the holder — John C. Malone chairs Qurate (Old QVC Group), and his own 6.6 %
row would have kept the 2009 Liberty statement open. A statement that cannot be read is
kept.

The reader (`proxy_statement.read_holder_rows`) takes every table with a name column, a
percent column and ownership words in its header — the 5 % section and the directors
and officers — not only the voting-power column `proxy_write` reads. The filing is the
newest DEF 14A or 10-K/A within 18 months (`latest_table_filing`). It runs in the
company scrape for the company itself (with the class end, from the same submissions
read) and over the whole graph with `manage.py close-absent-from-table` (scraper flags;
rebuild step 7), which also writes the table's holders (item 113, below).

Measured over the scrape list (2026-11-10): 64 US filers have a recent proxy, the
reader finds the table in 56 (858 rows; it misses BlackRock's, the New York Times',
Delek's, Karman's, Toast's, Trade Desk's, Verra's and Altria's). Guard on dev (read-only,
every write intercepted, 1,083 issuers, 665 tables read): **45 holdings on 32 issuers
end** — Sirius XM's Old QVC Group (40.15 %), Starz Acquisition (49.5 %) and CNA; Icahn's
groups on Occidental (2022) and Herc; Valor on Tesla (2011); Macquarie/Delaware and Lone
Pine on VeriSign (2014); Berkshire's 5.8 % of Apple (2024, since sold below 5 %); ACE on
Assured Guaranty (2010) … Each draft was checked holding by holding: role-based aliases
kept Qurate's Liberty 13D through Malone; a two-word match closed Berkshire on Bank of
America ("Warren E. Buffett/Berkshire Hathaway Inc.") and the Miller family's group on
Lennar; a directors-only table (Berkshire's own) closed BlackRock's 8 %; a missed
officers' table closed Edward W. Stack on Dick's — all fixed above. Apollo's and
Blackstone's 2003–2008 statements on Sirius XM stay open where their old text filing
could not be read.

### A holder that became the issuer's subsidiary (findings item 99 part 3)

Texaco's 13D of 2000-10-15 on Chevron (16.5 %, filed with the merger agreement) stayed
open long after Texaco became Chevron's subsidiary in 2001 — Chevron's own Exhibit 21
names it — and drew a two-company ownership cycle. A 13D/G statement whose holder the
issuer's live subsidiary statement names (its Exhibit 21 / 8.1, GLEIF's relationship
record) ends when it was filed **before** that statement: on the subsidiary relation's
stated start, else on the list's date, `until_reason = holder_is_subsidiary`,
`until_source_url` the list — an upper bound: the outside holding ended by then. A
statement filed after the list (a subsidiary holding its parent's shares now) and a 13F
are kept. Graph only, no EDGAR read (`sec_writer.close_held_by_subsidiary`): after every
Exhibit 21 read for the filer, and over the whole graph with
`manage.py close-held-by-subsidiary` (rebuild step 7). On dev (2026-11-11) it closes
exactly one: Texaco → Chevron.

### One statement filed under two reporting persons' CIKs — newest wins

A joint 13G names every reporting person of the **same** shares, and EDGAR files it
under whichever of them the agent picked. Berkshire Hathaway's 13G/As on Sirius XM
list the same eleven persons each time — Warren E. Buffett, Berkshire, National
Indemnity, GEICO, the pension trusts, Ted Weschler — Buffett and Berkshire each with
the whole block; the Feb-2025 amendment (as of 2024-12-31, 117,468,573 shares, 34.6 %)
went in under Buffett's CIK 0000315090, the Nov-2025 one (as of 2025-09-30,
124,807,117, 37.1 %) under Berkshire's 0001067983. `fetch_ownership_filings` keeps one
filing per holder and knew a holder only by the filer's CIK, so the older amendment
read as a second holder: Berkshire 37.1 % **and** a Person Buffett 34.6 % of the same
shares, 72 % of Sirius XM between them (findings item 93, 2026-11-10).
`close_reported_by_parent` above does not catch it — it needs a controlling edge from
one filer to the other, and Buffett holds Berkshire by a stake no SEC filing we read
states.

The feed runs newest first, so the rule is: every filing taken adds the names of its
**co-filers** — its reporting persons other than the filer itself (the XML's person
blocks; on the text path the name on each cover page, `_cover_page_names`;
`_co_filer_names`); an older filing whose chosen filer is among those names
(`_named_in`, the word-order-blind `_same_filer_name` — EDGAR writes 'BUFFETT WARREN
E') repeats that statement and is skipped — and so is every still older filing of
that filer, by the same names. A newer **exit** of the statement closes the older holding under
the other CIK on the exit's date instead (`group_closed`, as `closed_since` does for
one CIK). The match is by name because a 13G's person blocks carry no CIK.

Never the filer's own name: another CIK under that name is another legal entity. The
first guard run counted the newer filer too and dropped BlackRock's old parent (CIK
0001364742, 'Blackrock Inc.' on its 2024 13G/As) on 33 of dev's 91 issuer-side
issuers, because the new BlackRock, Inc. (0002012383) had filed a newer 13G under the
same name — the pair `close_reported_by_parent` closes rather than drops — and two
Liberty Media 13Ds on Sirius XM the same way.

Only passive filings feed it — a 13G, or a 13D with one reporting person
(`_co_filers_form_a_bloc` false). In a 13D group every member reports shares of its
own, so an older amendment under another member's CIK is that member's stake, not a
repetition. The holder is whoever filed the newest statement: on Sirius XM Berkshire,
on a company where Buffett's CIK filed last, the Person Buffett (`sec:0000315090`)
— the filing's own choice of filer, as it was before. Limits: a co-filer with shares
of its own on the same 13G (Weschler's 811,369, sole power) loses an older separate
filing of its own; that is a sub-5 % position here. Two parties that file separate
13Gs without naming each other are not joined by this rule.

Guard (2026-11-10, old vs new reader over the 91 issuers dev reads issuer-side, EDGAR
cached): 3 issuers change. Sirius XM loses Buffett's 2025 and 2024 filings (Berkshire's
37.1 % stays). VeriSign loses four 7.08 % statements of 2014 — Delaware Management
Holdings, Delaware Management Business Trust, Macquarie Bank, Macquarie Investment
Management — all co-filers of Macquarie Group's newer 13G (0.81 %), whose word they
were; the slots they held go to three older holders further down the feed. Tesla loses
Citadel Securities LLC (2020, a co-filer of Citadel Securities GP's newer 13G) and
Capital Ventures International (2016, named on a newer filing likewise).

## Quarterly Holdings — Form 13F

**For time travel** a 13F row is an as-of statement, so its quarter is never a
stated start: the earliest quarter a manager reported the holding in is a
**lower bound** (`since_basis = first_reported`, combined so a later quarter never
moves it), and `source_date` is the latest quarter. An edge a newer quarter no
longer confirms is `stale` — dimmed in the panel, and in time travel for the
years after its last confirmation.

Every institutional manager over $100M files a quarterly report of what it
holds. Since 2013 the information table is structured XML — issuer name, CUSIP,
dollar value, share count, voting authority — so unlike the pre-2024 schedules
there is no prose to parse at all.

**Why it matters: 13D/G only exists above 5%.** Nvidia's 0.9% of SpaceX or
PIF's 1.2% can never appear in a schedule; every one of them is in somebody's
13F. `manage.py sec-13f <company>` asks the issuer-side question — who holds
this company — via EDGAR full-text search (`efts.sec.gov`), which indexes the
info-table documents themselves.

The rules the implementation lives by (`fetch_13f_holders` / `run_sec_13f`):

- **CUSIP is the join key, harvested rather than licensed.** Info-table rows
  identify issuers only by CUSIP plus a free-text name typed by each filing
  agent ("APPLE INC" / "Apple Inc"). The CUSIP comes from the 13D/G covers
  we already read and from the first name-verified 13F rows, and is stamped on
  the entity fill-if-missing (`runner_sec._keep_cover_cusip`). Each statement's CUSIP is also
  kept on its own OWNS edge (`cover_cusip`), because a cover is typed by the holder and can
  name another company's security: Brandes' 13G/A about Orion Group Holdings states Utah
  Medical Products' CUSIP, was read first, and cost both companies their LEI (findings item
  178; 3 of 4,871 covers on dev state another company's code, two landed nowhere by the
  order of reading alone). The node therefore gives up its code on evidence only — another
  company's statements name it more often than its own do AND its own statements name a
  different one — and then takes the one most of its own holders state
  (`stated_cover_cusip`). Which of a company's own codes is current (a second class, a new
  code after a split, a foreign share's) is NOT decided from the covers: "most holders"
  changed 45 of dev's 1,213 nodes and lost seven LEI links, "the newest statement" kept
  Orion's typo. Every cover read
  keeps it (findings item 71, 2026-11-07): the issuer's own scrape and a
  filer's scrape for each company it holds (`run_sec_holdings` and the company
  scrape's holdings loop), XML schedules in all three spellings
  (`issuerCusips/issuerCusipNumber`, 13G's `issuerCusip`, 13D's `issuerCUSIP` —
  the last was never read, so no 13D gave its issuer a CUSIP) and older
  text/HTML covers ("CUSIP No. 46435G508", "00507V109 (CUSIP Number)", spaced
  "82968B 10 3"). Only nine characters with a right check digit count: a typo
  would hand the securities bridge another issuer's ISIN. Nine zeros are refused too, by
  this check and by the 13F reader's own: filers type them where an issuer has no CUSIP,
  their check digit is right, and four unrelated dev nodes carried them as their security
  (`gleif_isin.PLACEHOLDER_CUSIP`, findings item 227). Before, only the
  issuer's own XML schedules did — 75 of dev's 1,117 13D/G subjects carried
  one. Guard (80 of BlackRock's 2024 .txt covers, whose file names are the
  issuer's ISIN): 78 agree, the other two are what the cover itself states. One company legitimately
  has several CUSIPs (one per share class — SpaceX's filers report 84615Q103
  beside 69608A108), so a name-matching run must not lock onto the first CUSIP
  it sees, and CUSIP is **not** a dedup identifier.
- **Percentages are computed, never transcribed.** 13F reports counts and
  dollars; stake = shares ÷ shares outstanding through `_pct_of` with its
  precision floor. The denominator has two layers: the XBRL `companyconcept`
  endpoint (padded CIK), and — because a MULTI-class issuer's per-class cover
  facts are dimensioned and never reach the aggregated endpoints — a fallback
  that reads the newest 10-Q/10-K inline-XBRL cover and sums the classes.
  **An inline fact's displayed figure is multiplied by 10^`scale`**
  (`cover_facts`): Toast's cover shows "514" and "64" with `scale="6"`, i.e.
  514 million Class A and 64 million Class B. Read as written, a director's
  3,566 shares were 693.77 % of Class A. A share count above 100 % of its
  class is never stated: `_pct_of` returns no percentage and logs the
  denominator, because the database refuses such a stake and the refusal
  failed the whole company scrape.
  SpaceX's 13.18bn total (7.70bn Class A + 5.49bn Class B, stated to the share
  on its 10-Q cover) only exists via that fallback; it is where the press got
  the number too. **A 20-F cover counts UNDERLYING shares** while the
  issuer's 13F filers report ADRs/GDRs — Televisa's GDS bundles 585 of them,
  so that division is wrong by 585×. The 20-F cover is read all the same,
  marked `SharesOutstanding.underlying` (findings item 172): since 2026-03-18
  a foreign issuer's officers file Form 4, most for the shares themselves, and
  without a count Vale's fifteen officers (81 to 410,827 of 4.27bn common
  shares) were owners of unknown size under every stake filter. What the mark
  does: the count divides a Form 4 holding whose title names the share
  ("Common Shares", "Class A ordinary shares") and never one that names a
  bundle — a depositary receipt, a CPO, a unit (`sec_insiders._BUNDLE`); the
  13F path gets no total from it (`sec_shares.unbundled_total`); a cover
  counted more than fifteen months ago is not current. A cover fact under a
  receipt member is a part of the shares, not a class: Sony states 5.91bn
  ordinary shares and, under `dei:AdrMember`, the 523m of them held as ADRs —
  added up they were 6.43bn. A class the cover neither letters nor calls
  common or ordinary keeps its member name as its key, which no title
  matches: Inter & Co tags its two classes "ordinary" and "preference" while
  its Form 4s say "Class A", so those holdings stay counts. An issuer with no
  cover at all keeps honest counts and no percentage.
- **A 13D/G filer's name is kept as the filing writes it**
  (`sec_lookup.holder_display_name`, findings item 182). Every holder's name
  used to be title-cased, which gave "Sr One Capital Management, Llc" and
  "Nea 18 Venture Growth Equity, L.P." — and one filer two spellings, since a
  group's member list wrote the same node as spelt and the first filing read
  chose. Of 76 real filer names sampled, 57 arrive in ordinary casing and are
  now stored untouched ("BlackRock, Inc.", "RTW Investments, LP"). Only a
  name wholly in capitals is brought to ordinary casing, word by word; the
  initials of a legal form (LLC, L.P., LLP, PLC, N.A. — AG, NA, SA only as
  the last word) and roman numerals stay: "NGP XI US HOLDINGS, L.P." → "Ngp
  XI US Holdings, L.P.". What other initials in such a name stand for (NGP)
  cannot be told from the name.
- **A person who files a 13D/G is named as the name is spoken**
  (`sec_13dg._shown_name`, findings item 184). EDGAR's filer record names a
  person surname first ("ICAHN CARL C"), and both readers handed that on: the
  index page of a filing before 2025 shows the record, and the name field of a
  structured one is filled from it. 70 of dev's 169 13D/G persons read "Icahn
  Carl C", while Form 4 turned the same record round. Now, in this order:
  1. the filing's own spelling — the cover page's "Name of Reporting Person"
     for an older filing, the signature for a structured one — when it is the
     same person: the same full words in another order, initials that do not
     contradict ("Carl C. Icahn", "Pavel Baudiš"). A spelling that drops an
     initial the record has ("Craig Evans" for "Evans Craig E") only proves
     the order: the record's words are kept and turned, since the initial
     tells a father from his son;
  2. else, where Item 8 says the filer is a human being, the record's order is
     turned (`sec_lookup.surname_first_to_natural`: a suffix stays last, a
     surname keeps its particles — "von Ahn Luis" → "Luis von Ahn"). For a
     structured filing only when its name field is in the order of EDGAR's
     record (one filer-record read): many filers type their name as spoken;
  3. else the name stays. Nothing is turned on a guess about what the filer
     is, and a company's name is never touched.
  Known limit: a record that is itself in natural order ("Sergey Brin") with
  no spelling beside it comes out turned — one in 77 on dev. The node keeps
  the name its first writer gave it.
  A record carrying one of EDGAR's tags is never turned
  (`sec_lookup.is_tagged_record`, findings item 189): "ET AL" after the lead
  filer of a group, and the slash tags ("/NY/", "CO/IL", "/ADR"). The tag is
  not part of a name and was moved with the given names: 'SANDS RICHARD ET
  AL' — the number Richard Sands files his family's joint 13Ds under, beside
  the one of his Form 4s — came out "Richard Et Al Sands", and 'AMERICA MOVIL
  SAB DE CV/', read with another reporting person's type code, "Movil Sab De
  Cv/ America". Such a record stays as EDGAR writes it, for filers and
  co-filers alike; what the node is (person or company) is not decided here.
  "ET AL" marks the lead filer's own number, not a separate group: 426
  numbers in EDGAR's name list have such a record, Carl Icahn's once did.
- **A co-filer who is a person is named the same way, where EDGAR knows them**
  (`sec_13dg._member_name`, findings item 187). In the 112 structured group
  filings behind dev's groups, 159 co-filer blocks are coded as individuals:
  103 carry a CIK, and 25 of those are typed in the order of EDGAR's record
  ("Feld Peter A"); the rest are typed as spoken. A block coded IN with a CIK
  whose words are in the order of that filer's record is turned. The record is
  read only when the local name list holds the name as typed
  (`sec_names.lists_exactly`; 26 of the 103), since a name typed as spoken is
  not listed. A group schedule is signed once or by an attorney, so there is
  no spelling of the co-filer to take instead. A block without a CIK has no record to
  compare with, so the name list alone decides it (`_listed_surname_first_only`, findings
  item 226): turned when the list holds the name word for word and does NOT hold it with
  its last word first — the way a record would write a name typed as spoken. Of the 58
  such blocks on dev 53 are not listed (typed as spoken), "Nelson Peltz" and "Bradley S.
  Jacobs" are listed in both orders and stay, and the three typed surname first are turned
  ("DONDERO NANCY MARIE" → "Nancy Marie Dondero"); checked on the 151 blocks whose record
  is known, the list agrees with the record 150 times. Without a list the name stays as
  typed. A record itself in natural order ("Mat Ishbia") comes out turned — one in 25. Co-filers of filings
  before 2025 come from the header's GROUP MEMBERS lines, typed by the filer.
- **A 13F position in depositary receipts is measured in receipts**
  (`sec_shares.total_for_13f`, findings item 179). A 20-F filer's count is of
  shares whichever way it was read, and its 13F holders mostly hold the ADS:
  TSMC's stood over 25,932,524,521 shares, five to an ADS, a fifth of their
  stake. Which positions are receipts is told per position
  (`fetch_13f_holders` → `receipt`): by the CUSIP any filer's row titles as a
  receipt ("SPONSORED ADS", "ADR", "AMERICAN DEP SHS" — two of ten Toyota rows
  say "Com" over the ADR's CUSIP), else by the position's own title. One TSMC
  filer holds the Taiwan share itself (Y84629107), and that one keeps the
  share count. A receipt position is divided by the deposited class's count ÷
  the ratio of its quarter; by nothing when the issuer states no ratio or the
  receipt is on the preferred share ("SPON ADR PFD"). A domestic issuer's
  positions are divided by its total as before, and a 20-F **cover's** count
  still divides nothing but receipts.
- **A holding in depositary shares is measured through the issuer's stated
  ratio** (`sec_ads.py`, findings item 173). The concept API serves a 20-F's
  share count like a 10-K's — TSMC, Embraer, Toyota, América Móvil never
  reached the cover fallback — so "250 American Depositary Shares" at Embraer
  was divided by 722,766,139 common shares, a quarter of the holding. Such a
  count is marked `SharesOutstanding.foreign` (the fact's `form` is 20-F; the
  cover path's count is both `underlying` and `foreign`) and comes with
  `ads_ratios`, the issuer's statements of what one depositary share
  represents:
  - the **20-F cover page** names the registered securities: "American
    Depositary Shares, each representing eight Ordinary Shares" (Alibaba),
    "each of which represents one share of common stock" (MUFG), "each
    represented by one Equity Share" (Infosys), in a footnote "Each American
    Depositary Share representing ten shares of the registrant's Common
    Stock" (Toyota). The XBRL title fact is often cut short ("American
    Depositary Shares"), so the page's text is read; the hidden XBRL header
    is removed first, wherever it sits (after the cover in América Móvil's);
  - a cover that names no number (TSMC: "ADS representing such Common
    Shares") leaves the **report's body**, taken only when every statement in
    it agrees ("each ADS represents five (5) common shares");
  - the **newest F-6 that says**, when it was filed after that report — by
    the first statement in it, the fee table: Embraer's F-6 of 2026-10-30
    registers one share per ADS and attaches the old receipt, which says
    four. An older F-6 is left out: Baidu's is of 2005 (one share), its 20-F
    says eight;
  - no ratio from a receipt for something that is not a share (Televisa's
    GDS: five CPOs), from the CPO's own sentence, or from a preferred
    programme (Petrobras registers two ADSs, each for two shares). A ratio
    below one written the other way round ("ten ADSs represent one share")
    is not read.

  **The ratio changes**, so each statement is dated by its filing and a
  holding takes the one in force on its own day
  (`SharesOutstanding.ads_ratio(on)`): the newest on or before it, the oldest
  for a day before them all. A Form 4 of March 2026 at Embraer is measured at
  four, one of November at one. The edge's `shares_outstanding` is then a
  count of depositary shares like the holding — the deposited class's count
  divided by the ratio. Only a title that names a depositary share or receipt
  ("Depository", as Infosys' officers spell it, included) and nothing else;
  without a stated ratio, and for a CPO or a unit, the holding stays a count.
  A Form 4 title that names the **preferred** share and no common one
  ("Preferred Shares", "Series A Preferred Stock") gets no denominator either
  (`sec_insiders._names_the_preferred`): the counts read are of common shares —
  Petrobras's 3,250 preferred shares stood over its 7,442,231,382 common ones,
  and a large preferred position could win the edge from the common one beside
  it (findings item 180). A title that is only a ticker (Petrobras's "PETR4")
  is not told apart: that needs a ticker-to-class map nobody publishes for us.
  The ratio the issuer states now is kept on the node as `ads_ratio`
  (`runner_sec._keep_ads_ratio`): replaced when it states another, left alone
  by a scrape that read none. Cost: one more document per scrape of a 20-F
  filer whose count the concept API serves (its 20-F, cached like every
  filing). Replayed for the 89 issuers with open Form 4 holdings on dev
  (1,317 holdings): four change — three at TSMC, one at Embraer. **Not
  changed: the 13F path** still takes a concept-API count of a 20-F filer
  whole (a 13F position in ADRs over shares is wrong by the ratio; a 20-F
  filer may also list the share itself, and telling the two apart needs the
  position's CUSIP — findings item 179).
- **Option rows are not holdings.** 20 of BNP's 21 real SpaceX rows carry
  `putCall` — shares *underlying* contracts, owned by nobody. Skipped, as are
  `PRN` (debt principal) rows.
- **votingAuthority is deliberately not written.** It states the manager's
  authority over its own held shares — a different fact from
  `voting_power_pct`, which is a bloc's share of the issuer's votes. Mapping
  one onto the other would mark every index fund as a voting bloc.
- **The search is windowed to the current period.** Full-text search is
  relevance-ordered, NOT date-ordered — unwindowed, a widely-held issuer's
  sample mixes filings from years apart, and the first Televisa run wrote
  "current" positions with as-of dates spanning 2022–2026. `--window-days`
  (default 135 — one quarter plus the 45-day deadline) keeps only filings
  about the current reporting period; `0` disables it for a deliberate
  historical read.
- **Truncation is explicit.** `--limit` (default 100) caps the filings read
  within the window. For SpaceX (91 filings) that is complete; for a mega-cap
  it is a sample, and the command prints fetched-vs-total so nobody mistakes
  one for the other. Amendments (13F-HR/A) restate the whole table, so only
  the newest accession per filer is read. The sample's boundary moves from day
  to day: the 100 non-known filers are the top of EFTS's relevance order, and a
  filing that arrives and scores higher pushes the hundredth out. Dixon
  Financial Services (48 rows, 5 Class A + 620 Class B of Berkshire) ranked
  exactly 100th among the non-known filers on 2026-11-03 — in the sample on
  11-02, out on 11-01 and 11-03 (findings item 51). The rebuild's snapshot
  diff lists such a holder, come or gone together with its node, apart as
  sample churn rather than as a lost edge.
- **The discovery cap is shared by the queries, and a widely-held issuer's
  first query spends it.** The sweep stops at 2,500 filings across the
  queries [stored CUSIPs…, name]; Berkshire's class-A CUSIP alone returns
  2,466, so the class-B query (8,462 filings) adds ~34 and the name query is
  never swept. Nothing is lost by it: graph-known filers are asked for by CIK
  per query whatever the sweep found (6 class-B-only known filers all hold
  their edge), and the 100 non-known filers are taken in first-seen order, so
  every first-query filer precedes a later query's anyway. The several
  identifiers serve the rarely-held issuer (SpaceX: two CUSIPs and an
  abbreviated name, all under the cap). `filings_total` stays the largest of
  **every** query's total: a query the cap skips is still asked once for its
  count (findings item 53, 2026-11-04).
- **Filers the graph knows are asked for by CIK, and all of them are read.**
  Relevance ranks a mega-filer's single row among thousands at the tail of
  every query: on Berkshire's class-A CUSIP (2,352 hits) BlackRock, Vanguard,
  JPMorgan and 43 more sat at a median rank of 2,227; on the class-B CUSIP and
  the name (~8,000 hits each) mostly past the 2,500-hit discovery sweep (3 and 6
  of 46 found). Priority used to reorder only what the sweep found, so the
  2026-11-01 rebuild lost all 46 (findings item 40). Now every entity's
  `sec_cik` is also sent to EFTS as `ciks=` (`_13f_priority_filings`, 250 CIKs
  a request: 500 work, 1,200 are a 400 for the URL length), per query term and
  paged. Only hits for a filer asked for count, so a co-filer is not taken for a
  known holder. Every known filer found is fetched; `--limit` more fill in
  relevance order. A failed CIK batch is logged and counted, never fatal. The
  run-log row's note says what was selected: `146/8127 filings read; known
  filers: 46 of 1196 found by CIK`, plus the CIK searches that failed and the
  filers the CUSIP second pass added. When that second pass ran, the figures
  are both passes' — reads summed, the total the larger search's (its CUSIP
  set is a superset), the note says `in two passes` and the result carries
  `passes: 2`: on a fresh database Berkshire's first pass (the stored class-A
  CUSIP and the name) totalled 8,283 while the class-B CUSIP it learned had
  8,459, and the run reported the smaller search as if it were the whole
  (findings item 57, 2026-11-06). The rebuild replay prints the same counts.
- **Every SEC-written edge and claim carries `filing_type`** — "13F", "13G/A",
  "Form 4" — via `_short_form()`, which collapses both eras' spellings
  ("SCHEDULE 13G/A" / "SC 13G/A" → "13G/A"). GLEIF RR edges carry "RR" and UK
  PSC "PSC" for the same reason: the source names the register, the filing
  type names the rulebook, and the Sources panel shows "SEC EDGAR · 13F".
- **Values are dollars as filed.** The SEC dropped report-in-thousands in
  2023, but some filers still do it; values are stored as the source gave them
  (source fidelity beats a guessed correction).

## Executives — Form 3 / Form 4

### What these forms are

Any officer, director, or 10%-or-greater shareholder of a public company must
report their trades and holdings:

- **Form 3** — initial statement of beneficial ownership (filed when someone
  first becomes an insider)
- **Form 4** — report of a change in ownership (filed within 2 business days
  of each trade)

Both forms are structured **XML** with a fixed schema. This is far more reliable
than scraping DEF 14A proxy HTML, which is narrative and inconsistently formatted.

### The holding, and the class it is a holding of

A Form 4's rows are in order and each states the position *after* it, so the
**last row per security** is what the filing leaves the filer holding — not the
largest value across rows, which is the position midway through. Warren
Buffett's Form 4 of 15 July 2026 converts 8,000 Class A into 12,000,000 Class B
("owned following": 12,001,162) and gives the B away in four gifts (…1,162); the
largest value was the moment before the gifts (`_form4_holdings`). Direct and
indirect positions in the same security (a trust beside the person) are summed.
Derivative-table rows count only when they are plainly a class of common stock:
Berkshire's Class A is convertible into B, so its filers list their Class A in
Table II; an option, a unit, a right or a note is not a share held.

**A filing that states no position does not end the holding (findings item
160).** A grant of restricted stock units or options is filed on a Form 4 with
Table II rows only, and none of them is a share: it says nothing about the
common stock the insider holds. Valvoline's officers filed such Form 4s on
2026-11-25 (FY 2027 RSUs); taken as their newest position, seven holdings stated
on 2026-11-23 and 2026-06-03 were gone. So an insider whose newest filing has no
position row takes the holding of their newest older filing in the insider window
that has one (`_take_holding`); the role and its seat stay the newest filing's,
the OWNS edge carries the filing that states the shares (`holding_url` /
`holding_date`, `holding_source`), and so does a shared vehicle. A row of 0 —
sold out — is a position, and ends it. The person-centric lookup
(`fetch_insider_holding`) passes a grant-only Form 4 the same way. Measured on 14
issuers (361 insiders): 5 changed, each from no holding to the one an older filing
states.

**A count of one class is divided only by the count of that class** (`stake_for`).
The issuer's counts come dated and per class (`SharesOutstanding`,
`fetch_shares_outstanding_detail`): the plain `dei:EntityCommonStockSharesOutstanding`
series when its last value is no older than fifteen months before the day of the
scrape, else the newest 10-Q/10-K cover, whose per-class facts are told apart by
their XBRL context (`us-gaap:CommonClassAMember`). Berkshire's plain series ended
in April 2011 — it reports per class since — and its last value, 941,481 Class A
shares, divided Buffett's 12,001,162 Class B count into a stake of **1,274 %**.
Now: 188,290 Class A of 488,450 = 38.5 %, the edge carrying the class with the
largest percentage (`share_class`), the count of that class (`shares_outstanding`)
and the cover's date (`denominator_date`). A title naming no class, or a class the
issuer does not state, gets no percentage on a multi-class issuer; an unclassed
issuer total divides any title, as before. The 13F path keeps the total.

### A vehicle several insiders report is one owner

A Form 3/4 lists each position on its own row: the shares held directly, and
each indirect one with the words naming its holder ("By Control Trust", "By
Spouse"). Each insider's edge sums them. A family's shared vehicle is in every
member's filing, so the sum counted it once per member: America Movil's Form 3s
of March 2026 by Carlos and Patrick Slim Domit each list "By Control Trust"
17,742,515,522, "By Control Empresarial Trust by Control Empresarial"
10,933,355,873 and "By GFI" 196,009,735 Series B shares (Vanessa Hajj Slim's
the Control Empresarial one), and the family held 169 % of the class (findings
item 111; the panel's over-100 % flag of item 110 showed it).

Since 2026-11-12 (the user's choice: the vehicle is the owner) an indirect
position that two or more insiders of one issuer report **alike — the same
security, the same words, the same count to the share** — is written once, from
a node named as the filers name the holder ("Control Trust", "GFI"), and taken
off each insider's holding (`sec_insiders.split_shared_blocks`, in the issuer's
insider scan) — when it is at least 0.1 % of its class (`VEHICLE_MIN_PCT`) and
its words name a holder (a capitalised name, no "See footnote"). The guard read
the insiders of the 83 issuers dev holds Form 4 stakes in: identical counts at
7 of them, and the floor and the name keep exactly the shared holders —
America Movil's three blocks, Molson Coors' Adolph Coors Company LLC, five of
Innovex's Amberjack and Intervale funds (reported by two of their general
partners) — and drop the coincidences: TSMC's officers each hold 7,036 or
20,190 shares "LTI Trust" (equal grants), Wells Fargo's 893.67 "Through 401(k)
Plan" (three people), two unrelated insiders 2,000 "Spouse"; Alignment
Healthcare's General Atlantic funds write "See footnote", NYT's Sulzberger
family a bare "trust" — those stay as filed. An insider — a person, or a company such as a fund's general partner —
whose filing held nothing else keeps no Form 4 edge of their own; the
vehicle's edge carries what it said. The vehicle node is found
among the issuer's own vehicles only (`runner_sec._write_shared_vehicles`,
`_upsert_entity_by_name(by_name=False)`): "GFI" is how these filings name
Grupo Financiero Inbursa, and a name search would hand it any GFI. The
person-centric lookup, which reads one person's filing at a time, takes a known
vehicle out by its name, class and count (`sec_insiders.without_vehicles`). People
are not linked to the vehicle: the filings call them "trust participants" in a
footnote, and footnotes are not read — each filer words them differently (the
user, 2026-11-12). The same limit leaves a vehicle hidden in another position
as filed: Daniel Hajj Aboumrad reports the three blocks inside "By Spouse"
29,762,794,676, which only his footnote breaks down, so America Movil still sums
a little over 100 % (55 % without his position).

### Of record versus beneficial — a 13D/G statement beats the Form 4 count

A Form 4 reports what is registered to the insider; a Schedule 13D/G reports
what they *beneficially own* — voting and dispositive power, the number the
SEC's own 5 % and 10 % lines are measured against, with the filer's
disclaimers applied. The two can differ a lot. Elon Musk's Form 4 of 17 June
2026 leaves him 1,123,324,786 Tesla shares: 413.2 M in his trust, 286.4 M
restricted shares from the 2018 award he had just exercised, and 423.7 M
restricted shares of the 2025 CEO Performance Award. His 13G/A (amendment 17,
same day) states 699,580,882 shares, **19.9 %**, and says why the 423.7 M are
left out: he disclaims beneficial ownership, they sit under a voting agreement
with an irrevocable proxy to Tesla's secretary, and they vest in 2033 or 2035
only if the tranches are earned. Divided by the 10-Q count the Form 4 figure is
28.4 %, "controlling" by the 20 % line — a control he does not have. The Form 4
reader cannot read that footnote; the 13D/G already has.

So **where the holder has filed a 13D/G that has not ended, that is the stake**
(`sec_writer.stated_by_13dg`, asked at all three Form 4 write sites in the
runner: the officer/director with shares, the 10 % owner that is a company, the
person-centric pass). The Form 4 sets the stake only for insiders who file no
13D/G — most officers and directors. The 13D/G is then the whole statement,
count and percentage and date: a Form 4 count beside a 13D/G percentage would
not add up. The cost is that a trade shows only when the next 13D/G amendment
lands (within 45 days of a year-end for passive filers; promptly for a 13D
filer's material change), which is right for a map of control. A 13D/G that
reported an exit (`until`) no longer speaks for the pair, and the Form 4 writes
again. The run notes each yielded holding (`insider owner (13D/G states the
holding)`), writes nothing for it.

The rule also holds where two edges of the pair MEET rather than where one is
written: a person merge folding the duplicate's edge onto the survivor's, and a
detach falling back to another claim (`owns_merge.statement_rank`, a step of
`answer_rank` below credibility: a Form 3/4 ranks under an open 13D/G of the same
source). Before, the later date decided there, and the rebuild of 2026-11-07
showed it: a Form 4 found for a person's Wikidata node landed beside the 13G/A on
their EDGAR node, and the merge kept the Form 4 — Marcos Galperin → MercadoLibre
0.0001 % (13G/A 1.7 %), Antonio Gracias → SpaceX, Joseph Tsai → Alibaba (findings
item 73).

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

Filter for `form` values `3`, `4`, `3/A`, `4/A`. Deduplicate by the filer's
CIK (first 10 digits of accession, stripped of dashes) to get one entry per
insider — the most recent filing has their current title.

### Primary document path caveat

Some entries in `primaryDocument` are prefixed with an XSLT stylesheet path,
e.g. `xslF345X06/form4.xml`. When fetched, this path serves an HTML-rendered
version, not the raw XML. Strip any leading `something/` prefix to get the
actual filename:

```python
primary_doc = primary_doc.split("/")[-1] if "/" in primary_doc else primary_doc
```

### Archive URL

Form 3/4 filings are stored under the **issuer's CIK** in EDGAR Archives, even
when the accession number's leading digits are a filing agent's CIK:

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

The title box can say **"See Remarks"** — EDGAR's own pointer to the filing-level
`<remarks>` element, where the filer wrote the title (Berkshire's 2026 Form 4s:
`<officerTitle>See Remarks</officerTitle>` … `<remarks>Senior Vice President and Chief
Financial Officer</remarks>`). The reader maps the remarks (→ CFO, General Counsel,
Chairman, …) **only when they read as a title** — short, no sentence — and otherwise
records a plain "Officer": never the placeholder, never the paragraph, and never a role
mined out of a sentence, because the sentence can describe a post at another company.
Televisa's Form 4 says "Mr. Valim is the Chief Executive Officer of izzi, Grupo Televisa,
S.A.B.'s cable company, and on that basis he may be considered an officer of Grupo
Televisa" — an officer of Televisa, the CEO of its subsidiary (`_officer_role`,
`_looks_like_title`). Until 2026-10-25 the
pointer itself reached the graph as a role on five dev seats, in two spellings.

EDGAR's record names a person surname first ("Cook Timothy D", "Umpleby III Donald J").
The reader shows the owner as the form and the record write them (`sec_insiders._owner_name`,
findings items 186 and 195), by the functions the 13D/G reader uses:

1. **The form's own signature, where it names the owner**
   (`sec_13dg_text.signed_names` + `spelled_by_document`): "/s/ Rose Z. Pierson,
   Attorney-in-Fact for Donald J. Umpleby III" gives "Donald J. Umpleby III" — the same
   full words as the record, initials that do not contradict. An attorney's own name is
   nobody's spelling but the attorney's. A signature that repeats the record word for
   word says the record is in spoken order already ("Sandeep Reddy" — turned, it was
   "Reddy Sandeep"); one with a comma after its first word ("Sharps, Robert W.") is
   surname first and is turned.
2. **Else EDGAR's record, its words moved and never respelt**
   (`sec_lookup.person_record_name`): the surname goes last, a suffix after it wherever the
   record set it, a state tag ("/NY") is dropped. Only a record wholly in capitals is
   brought to ordinary casing, per run of letters ("O'BRIEN" → "O'Brien", "III" kept) —
   by a person's rule (`sec_lookup.person_display_name`), not the company's
   `holder_display_name`, which keeps a legal form's initials and every roman numeral
   and made "Jinping XI", "NA Li" and "VI Nguyen" (findings item 223). Form D's related
   persons, typed in capitals as most are, use the same rule (item 221).
   Capitalising every word made "Kevin Gregory Mcallister", "Amie Thuener O'toole", "Irene
   Yun-lien Lee" and "James W Iii Hunt" — 122 of dev's 1,760 SEC persons.

Left as they are: a record in spoken order whose form only the attorney signs ("Daniel K
Weiss" → "K Weiss Daniel", item 195), a double surname nobody signs ("de Oliveira Maia
Rachel"). A capitals-only record gets its "Mc" capital back ("MCCARTHY" → "McCarthy",
`names.restore_mc`, findings item 222): every source that writes names properly writes
"McX"; "Mac" is left alone ("Mackenzie" and "MacGregor" both exist). The rule sits in the
person casing itself (`sec_lookup.person_display_name`), so a Form D person and a 13D/G
person typed in capitals get it too. The issuer's owner list
(`sec_roster`) has no signature and uses step 2 alone.

This is **a person's only**: a name with a
legal-entity suffix is kept as filed. Embraer files Form 4s as a director of Eve
Holding; turned around, "EMBRAER S.A." became "S.a Embraer", lost the suffix that
tells the runner it is a company, and was minted a Person with Embraer's CIK and a
Director seat (findings item 21, 2026-10-31). The runner never gives a company a
Person node or a seat, and a reporting owner whose CIK an Entity already holds is
that company, whatever the name looks like; its holding is written from that
Entity, found by the CIK. The relationship flags are written
as `1` by older filings and as `true` by newer ones (Apple's 2026 Form 3 for its
new CEO) — read both, or the newest insiders vanish.

### Which insiders — the last 15 months

Insiders are listed from every Form 3, 4 **and 5** (`INSIDER_FORMS`) filed in
the **15 months** before the issuer's newest one (`FORM4_WINDOW_DAYS = 456`).
Form 5 is the annual statement of what needed no Form 4 — gifts, small
acquisitions — in the same XML; a director who only ever files that was not
listed until the window read it (WesBanco's Michael J Crawford, Form 5 of
2026-02-10; findings item 119). Newest first, one per reporting
person — up to `MAX_FORM4_FETCH = 60` people. The window is read whole: when EDGAR's
inline index (the newest ~1,000 filings) ends inside it — JPMorgan's on 2025-11-10,
its window from 2025-07-16 — the next submissions page is read for the rest, and the
seat dating below reuses that page. `MAX_FORM4_SCAN = 1000` documents is only a
runaway guard and logs a warning when it binds. At 300 it was a rule: TSMC filed 333
Form 3/4s in eight months, and when 30 new Form 4s arrived on 2026-11-10 its seven
directors — National Development Fund among them, each with one Form 3 of
2026-03-18 — fell past the 300th document and left the graph (findings item 105).
Most sitting directors file at least once a year (the annual grant), so the window
holds most of the board; someone whose last filing is older is not listed here.
Not every board grants yearly: Robyn Denholm, Tesla's chair, last filed on
2025-05-08 and Meryl Witmer, a Berkshire director, on 2025-03-04 — both outside
the window. They get their seats from the proxy's roster (the section after
this one), and their holdings from the person-centric pass below it.

It used to be the newest **50 documents**, and a few officers filing often used them
up: Bank of America listed 8 of its 29 insiders, none of the nine directors of its
2026-05-06 grant (Clayton Rose among them) nor its CFO; PBF Energy lost the five
directors who filed on 2026-04-30, at documents 51–55. Which board a rebuild wrote
depended on the officers' trading that month (findings item 9, 2026-10-31). Over
the 136 SEC filers of the scrape list the window is 4,975 documents (median 15,
Alphabet 226; TSMC 333 on 2026-11-11), read once — Archives documents are cached.

### A board without grants — the proxy's roster (`sec_roster.py`, findings item 115)

The window rests on "every sitting director files at least once a year". A
board that gets no stock grants does not: Berkshire Hathaway's window held 2 of
its 13 directors (Kenneth Chenault's only filing is his Form 3 of 2020, Stephen
Burke's of 2009), Tesla's 3. Two things EDGAR has say who sits on the board,
and neither does alone:

- **The proxy's ownership table** (the newest DEF 14A or 10-K/A,
  `proxy_statement.latest_table_filing`) names every director, nominee and named
  executive officer as of its record date — by name only.
- **The issuer's reporting owners** (`cgi-bin/own-disp?action=getissuer&CIK=…`,
  one request; `issuer_owners`) lists everyone who ever filed a Form 3/4/5 about
  the company, with the person's CIK and a "Type of Owner" (director / officer:
  title / 10 percent owner) — Berkshire's 23 include Bill Gates, David Gottesman
  and Thomas Murphy sr., long gone: leaving a board needs no filing.

A person the proxy names **and** the owner list holds as a director who is no
officer gets a Director seat (`roster_insiders`, called by `scrape_company`
after `fetch_executives`, for the people its list lacks). The records have the
window's shape, so the seat writer, the claims and the departures pass take
them as they are.

**The name match is strict** (`match_owner`): the surname and the first name —
or a nickname of it ("Joe Gebbia" ~ Gebbia Joseph; the table is `names.NICKNAMES`,
shared with the duplicate-person scan, and a short name of two formal names — "Steve" —
meets either, so two such owners leave it undecided; findings item 224), or initials for the given
names ("JB Straubel" ~ Straubel Jeffrey B) — never a surname alone and never a
shared first letter. Where father and son are both owners (MURPHY THOMAS S and
MURPHY THOMAS S JR) only a suffix the proxy states decides; a middle initial
tells Susan A. Buffett from BUFFETT SUSAN T. Two candidates left → no seat.
Whether the window already lists the person is asked generously (`has_seat`:
the surname and one shared initial) and then by CIK, so nobody is written
twice.

**The start** is the person's own newest Form 3 about the issuer (`own_form3`:
their submissions, Form 3s only, up to `MAX_PERSON_FORM3 = 25` — one per
company they ever joined, where their Form 4s about other companies would bury
it). Its date is the seat's `since` and the filing its source. It also decides
the role where it is the person's own: JB Straubel is "officer: Chief
Technology Officer" in the owner list (2010) and a director by his Form 3 of
2023. A joint Form 3 (a fund and its director) only dates the seat. Without a
Form 3 — Howard Buffett, a director since 1993 — the seat has no start and the
proxy is its source. The owner list's date column is not used: it is neither
the first nor the newest filing.

**Only where silence is the rule.** At a board that grants shares every year, a
director who is in the proxy and not in the window has usually **left** — at
the very meeting the proxy was written for. Pool's 2026 proxy names Carlos
Sabater: his last grant is of May 2025, every other director filed one in May
2026. The first version of this reader gave 33 seats on dev, and 13 were such
people (ONEOK's two, Valvoline's, Herc's, HubSpot's …). So a seat is given

- on a **quiet board** — the window lacks at least as many of the proxy's
  outside directors as it holds (`seated_directors`): Berkshire lacks 8 and
  holds 1, Tesla 5 and 3; or
- to a director who has **filed nothing since their Form 3** about the issuer,
  about any company (`silent_since`, read off their own index): no grants to
  file for — a shareholder's nominee, as Eve's Luis Carlos Affonso (Embraer) or
  LifeStance's Katherine Wood; or
- to a director who **did file inside the window, jointly** (`filed_jointly`,
  findings item 118): the window lists a filing under its first reporting
  owner, and a director who reports together with the fund they sit for is a
  later one — Innovex's Jason Turowsky, last of the reporting owners of the
  Form 4 of 2026-08-10 that Amberjack Capital Partners leads. The window
  credited the fund, so he looked like a director who had stopped filing. The
  person's own Form 4/5s since the window's start are opened (at most
  `MAX_PERSON_LATER = 8`) for one about the issuer in which their own block is
  flagged a director. The flag alone is no proof — a joint filing copies it to
  every filer, and 31 of the 33 later owners so flagged in the windows of dev's
  issuers are the funds' own entities — so the proxy's name stays the
  condition: only a person the proxy names is asked about.

Everybody else stays out: a director who filed yearly and then stopped is more
likely gone than quiet, and an open seat for somebody who left is the worse
error.

**Outside directors only.** The table also lists last year's named executive
officers, and those include the departed: Molson Coors' 2026 proxy names Gavin
Hattersley, who retired as chief executive in 2025 — and a departed officer
files nothing more, so he looks exactly like a director without grants. An
officer who serves files for the yearly grant and is in the window.

**No holding** is written from a roster record: a Form 3's count is as old as
the seat. The person-centric pass below asks each seat holder's own Form 4s as
for anybody else.

**Not found:** a person EDGAR lists under no matching name (Tesla's "Tom Zhu" is
Zhu Xiaotong — in the window anyway) or not at all (Wallace Weitz files nothing
under Berkshire). A director who is not standing again is listed until the
next proxy. Measured on dev (2026-11-14, read-only): 86 companies with SEC seats, 66 with
a table; 16 seats at 5 companies — Berkshire 8 (6 → 14 insiders), Tesla 5,
Eve, LifeStance and Symbotic 1 each; 218 requests for the 26 companies that had
anybody to look up. Left for other findings: a director named only as the
second reporting owner of a joint Form 4 (Innovex) and one who files Form 5
instead of Form 4 (WesBanco) are in neither list.

### People the window misses — the person-centric pass

After the issuer-side scan, every person who holds an **open seat** at the company
(from Wikidata or an earlier scrape) and has no ownership edge to it is looked up
by their own filings (`runner_sec._seat_holders_pass`, `fetch_insider_holding`): each
person once, up to `MAX_INSIDER_LOOKUPS = 15` per pass, **in turn**: those never asked first,
then those asked longest ago, by id within a tie (`runner_sec._seats_to_ask`; the time of the ask
is `form4_asked_at` on the person's open seats at the company, `_mark_seat_asked`). In id
order alone, a person asked with nothing found — no Form 4 of their own, as most directors a
knowledge base names — kept the slot on every run, and at a company with more than fifteen
such seats whoever sorted behind them was never asked: 11 of the 54 passes of the 2026-11-23
rebuild asked exactly fifteen, Bank of America's and Morgan Stanley's among them (findings
item 154). The requests per pass are the same; a run-all's second pass now asks the next
fifteen. **Only the living are asked**: a
founder's role stays open after the death (`roles.end_seats_at_death`), and the newest Form 4
of a dead person is not what they hold — Steve Jobs († 2011) got his Form 4 of 2007 as an open
Apple stake once the bulk name list resolved his name, and 31 dead founders (Henri Nestlé,
Henry Wells …) were searched on EDGAR at every scrape (findings item 149). The pass — these lookups
and the 8-K departures below — runs at the end of the SEC scrape and **once more at
the end of a run-all** when a later source added seat holders without a holding
(`runner_sec.rerun_for_new_seats` → `run_sec_seat_holders`, the issuer's share count from
the cached XBRL fetch; the result carries `seats_rerun`, the on-demand run log a row
with reason `new_seats`). The registers run before the knowledge bases (findings item
60), so on the SEC's own run Wikidata's officers are not there yet: in the 2026-11-06
rebuild 22 of them kept their CIK but lost their item id, five lost their Form 4
holding and their CIK, and the big filers' run-all totals fell by exactly those persons
(findings item 67). The rerun reads the filer's seats under the id the node has
when it asks (`runner_sec.seat_rerun_target`, `_node_id_now`): the SEC run writes a filer
that GLEIF never loaded as `sec:{CIK}`, Wikidata then states its LEI and the node is
renamed `lei:{LEI}` with a forwarding row — the old id answered "no seats", and BofA,
NYT, Wells Fargo and Morgan Stanley never got the second pass (rebuild 2026-11-07b,
findings item 67 b). A person who already holds a CIK is asked
by it. Otherwise the name is searched in EDGAR's filer index, and that search
matches from the start of EDGAR's own spelling, which is **surname first**
("DENHOLM ROBYN M"): "Robyn Denholm" finds nobody, "Denholm Robyn" finds her. So
`_lookup_person_ciks` asks surname first (given name, surname; a middle name and
Jr./Sr./III left out), then the name as given (an SEC-styled name already is surname
first). A search with one match names the filer, which is kept only when it has the
given name and the surname; a search with several gives CIKs alone, up to
`MAX_PERSON_CANDIDATES = 5`, and each candidate is tried in turn: their newest
`MAX_PERSON_FORM4 = 20` Form 4s are opened until one names the company as issuer
(`issuerCik`), which is what tells namesakes apart.

The holding found is written as a Form 4 holding, and the CIK it was filed under is
given to the person when no other vertex holds it (one CIK, one party) — which keys
them `sec:` (`node_ids`, a CIK outranks a QID), the old id forwarding. Until
2026-11-01 the search asked with the name as stored, so this pass never found
anyone whose name came from Wikidata; the 50-document cap had hidden that, and the
15-month window showed it (findings item 29: Denholm and Witmer lost their CIKs
and holdings in the rebuild of 2026-10-31b).

When another **person** already holds that CIK, the holding is theirs — the
Form 4's own reporting owner — and the 13D/G check and the write go to that node,
not to the seat holder that asked (`runner_sec._holder_of_found_cik`); the two are
left to the person dedup. A CIK a **company** holds is not this person's filing:
nothing is written. Before 2026-11-07 the seat holder took the holding: the
check asked the Wikidata twin, which held no 13G while the person's EDGAR node
did, so Galperin, Gracias and Tsai each got a Form 4 edge beside their 13G, and
the merge kept the Form 4 (findings item 73; the merge side is
`owns_merge.statement_rank`).

### When a seat began — Form 3

A Form 4 dates a **trade**; it says nothing about when the person took the seat,
so the SEC role edges carried no start date at all (204 on dev, none dated by SEC
itself — the few that had one had borrowed it from Wikidata). A **Form 3** is
filed within ten days of becoming an insider and its `periodOfReport` is the
appointment date to the day: John Ternus's Form 3 says 2026-09-01, Apple's stated
transition date; Jennifer Newstead's 2026-03-01.

`fetch_executives` therefore keeps reading **Form 3s past the insider cap** (they
are a few a year; `MAX_FORM3_SCAN`) and attaches `since` to the listed person when
the Form 3 is for the **same seat** as their current one (`canonical_role`). A
Form 3 for a different seat — VP then, CEO now — dates the wrong thing and is left
alone. The inline submissions index holds only the newest ~1,000 filings (Microsoft:
back to August 2020), so while a listed person is still undated the **older index
pages** (`filings.files`; Microsoft has two, 2008–2020 and 1994–2008, with 58 Form 3s)
are read too — at most `MAX_OLDER_PAGES` pages and `MAX_OLDER_FORM3` documents,
Form 3 entries only (`_date_from_older_pages`). Index pages are never cached; the
Form 3 documents are. That dated Amy Hood (CFO, 2013-05-08) and Alice Jolla
(2020-07-31); Kathleen Hogan's Form 3 is for a different seat and Brad Smith's
appointment (2002) predates electronic Form 3s (mid-2003) — nothing in EDGAR
dates those, only Wikidata can.

One more trap: a Form 3 dates the day the person became **subject to Section 16**,
which is their appointment only when the company already was. When the company
itself becomes subject — a listing, a lost foreign-private-issuer status — every
sitting officer and director files a Form 3 on the same day: Embraer's whole board
came out as "since 2026-03-18". A Form 3 date shared by `FORM3_CLUSTER` (3) or more
people is the issuer's event, not a seat, and is dropped (`_drop_issuer_event_dates`).

### When a seat ended — "Former …" Form 4s and 8-K Item 5.02

A departing insider files nothing, so the roles list only ever grew: every
executive who had ever filed a Form 4 in the index window stayed "current". Two
statements of a departure exist on EDGAR, and both now close the seat
(`_close_role_sec`, `until` on the edge, a claim beside it):

* **A Form 4 whose relationship is "Other: Former Chief Financial Officer".** The
  insider's newest filing says the seat ended; `periodOfReport` dates it. Rare,
  but structured and exact. Where there is no seat to close — a database built
  after the departure — the seat is written CLOSED: the person's own filing
  states the position and its end, their Form 3 (inline or on an older page)
  its start. Until 2026-11-07 a departure only closed a seat already on the
  graph ("never mint someone to close"), and Verra Mobility's CFO Craig Conti,
  whose "Former Chief Financial Officer" Form 4 came a day before that night's
  rebuild, was in the database before with a closed seat and absent from the
  new one (findings item 74, the user's option (a)). An 8-K stays narrative:
  it still closes only seats it finds.
* **Form 8-K, Item 5.02** ("Departure of Directors or Certain Officers …"), which a
  company must file within four business days. The submissions index carries an
  `items` field per filing, so the 8-Ks that carry Item 5.02 are known **without
  opening any document**; the newest `MAX_8K_FETCH` are read (Archives files —
  cached forever). The item text is running text — the closing claim is graded
  `narrative`, the weakest reading there is — so it is read **only for names we
  already list** (this scan plus the people already on the graph) and never to
  mint anyone. A sentence must name the person (surname plus first name or an
  honorific — a bare surname never matches) and say a seat ends; the date is the
  sentence's *effective* date when stated, else — for a departure already in the
  past ("resigned", "passed away") — the sentence's own date or the filing date.
  A forward-looking notice with no effective date is **not** closed: Reid
  Hoffman's "decided not to stand for re-election at the annual meeting" leaves
  him serving until a meeting whose date the text does not give. Where the
  sentence names the seat ("from his role as Chief Executive Officer to Executive
  Chair"), only that seat closes; Tim Cook keeps his board seat. The item's statutory
  heading ("Departure of Directors or Certain Officers; Election of Directors; …") is
  stripped before reading and a lettered paragraph ("b) On May 4, 2025 …") starts its
  own sentence: until 2026-10-25 the heading stayed glued to paragraph b) of Berkshire's
  May-2025 8-K, its word "Departure" made that paragraph a departure, and Greg Abel —
  named in it as the *appointed* CEO — was closed on the day his seat began. A **succession**
  names two people — "Mr. Borders succeeds Chris Kondo in the role of Principal
  Accounting Officer", "following a transition of duties from Kate Adams" — and
  only the person named *after* the verb is leaving; the successor before it stays
  open, and the sentence's date (the successor's start) ends the seat.

A closed seat is a new spell if reasserted later: Steve Jobs's two CEO tenures
are two edges, which is what the timeline exists to show.

**Which record said so.** Every seat claim names its filing in `filing_type`, as
the ownership claims always did: "Form 3" for an initial statement, "Form 4" for
any later one (`sec_writer.form_label` reads the document type), "Form D" for a
private company's officers and directors, "8-K" for an Item 5.02 departure — so
the Sources panel reads "SEC EDGAR · Form 4" beside a seat as beside a holding.
An ownership claim is keyed by the filing's **family** (`claims.filing_family`:
Form 3/4/5, Schedule 13D/G, 13F, Exhibit 21, EX-8.1, the acquirer's XBRL), so a
Form 4 and a 13G about one pair are two claims and two panel lines — the register
made two statements — while an amendment updates its family's claim
(2026-10-26; see *Claims* in docs/data-model.md). A departure is recorded on the
**same claim** as the appointment (one claim per source and position): the claim keeps the appointment's `filing_type`,
`source_url` and `read_from` and gains the departure's `until_source_url` and
`until_read_from` (`claims.close_role_claim`); the seat edge likewise keeps its
own citation and cites the closing filing in `until_source_url`. A later Form 4
re-read of the closed seat brings no end and the same start, and leaves the end
alone (`claims._END_KEPT`) — it used to write "open" over the 8-K's departure.
A seat of someone since dead is closed on the death date instead, by the
graph's own rule (`until_reason = death`, see docs/data-model.md). Claims written
before 2026-10-25 carry no filing type; the next scrape of the company rewrites
them.

---

## Voting power — the proxy statement (DEF 14A)

`app/scraper/proxy_statement.py` reads the "Security Ownership of Certain
Beneficial Owners and Management" table of a company's latest DEF 14A. It is
the one SEC document that states each person's share of the **votes** across
share classes: Page 27.4 % and Brin 25.3 % of Alphabet's, Zuckerberg 60.8 % of
Meta's, Buffett 30.2 % of Berkshire's — numbers a Form 4 (shares per class) or a
13D/G (a group's bloc) never give. Manual only: `POST /scraper/proxy-statement/run`
reads, `/write` records it.

**What `/write` records** (`proxy_write.py`, findings item 46). For every owner
with a figure that the graph already links to the company, an SEC EDGAR
**claim** — `filing_type` "DEF 14A" (its own filing family, so it sits beside
the pair's 13D/G or Form 4 claim instead of overwriting it), `voting_power_pct`,
`read_from` "table", the filing as `source_url`, its date as `source_date` — and
the figure on the pair's active OWNS edge. It draws no new edge (the table names
people, not the stake's evidence), writes nothing for "below 1 %", and never
renames a node: until 2026-11-03 it set "Brin Sergey" to "Sergey Brin" with no
claim or history, and wrote the figure with no claim at all. The company is
found by `entity_id` or the shared resolver, and its stored CIK goes to the
reader; the old name lookup asked for `(c:Company)`, a type that does not exist.

**The company** is resolved like every SEC scrape: the CIK the caller holds,
else `search_company`; then the newest `DEF 14A` in the submissions file. The
old browse-edgar name search matched the start of the registered name, so
"Amazon.com" never found AMAZON COM INC (findings item 47).

**The table is read as a grid** (findings item 47). Each `<table>` is expanded
into columns — colspan and rowspan — the rows above the first owner row name
the columns, and every figure is read from under its header:

- the **total voting power** column ("Total Voting Power", "Percentage of
  Aggregate Voting Power"; a total beats a per-class voting column), or
- the **percent of class** column, but only when the company has **one** voting
  class. A filing that names a second class anywhere ("Class B common stock",
  "Class B Stock") is multi-class, and its percent of class is not a share of
  the votes: Vanguard's 11.68 % of Ford's common stock is not 11.68 % of Ford's
  votes, the Class B stock carries 40 %. A multi-class filing without a voting
  column (Ford, Nike, Comcast in 2026) states nobody's voting power, and the
  reader returns none, with a note.

`*` is the proxies' "less than 1 %": the owner gets `below_one_percent: true`
and no number. Section headings ("Executive Officers and Directors", "5%
Shareholders") and the group total ("All executive officers and directors as a
group") are not owners, nor are the lines a table prints under one holder's
own row — "Shares subject to voting proxy" and "Total" under the founder at
Figma and Reddit (another holder's shares, named in its own row, and the sum
of the two; findings item 168). A person's second row (Berkshire's Class B line, no
name) continues the person above. Footnote marks, superscripts and a street
address after the name (Amazon, Microsoft) are dropped; an owner listed twice
(Tesla's Musk, as a 5 % holder and as an officer) is kept once.

The old reader guessed by position and read `*` as 0.4: Pichai, Porat, Hennessy
and Shriram got 0.4 % of Alphabet's votes, and Robin L. Washington, who holds
no shares, 92.2 % — the Class B column of the group row below her. It took a
defined-terms table at Nike and a director's biography at Comcast for the
ownership table. The tests read the real 2026 tables of all ten issuers
(`tests/scraper/fixtures/def14a_*_2026.html`).

## The table's 5 % holders — owners no statement names (findings item 86)

A controlling holder that files no Schedule 13D/G is invisible to the 13D/G
reader. Skydance's graph showed David Ellison as founder and CEO and **nobody
owning the company**: EDGAR holds no statement under the issuer, and the only
public record is the ownership table of its 10-K/A (2026-04-24, Part III Item
12): Harbor Lights Entertainment, Inc. with 31,500,087 Class A shares = 100 %.
The issuer's own SEC scrape now writes the table's 5 % holders where no
statement speaks for the pair (`sec_writer.write_table_holders`, called by
`read_table_and_close(..., write=True)` beside the absence rule above — the
same filing, one request).

**Where it runs** — in the issuer's own scrape, and over the whole graph in
`manage.py close-absent-from-table` (rebuild step 7), which writes as well as
closes since findings item 113. A holder is found among the nodes the graph
holds, so the issuer's own scrape depends on what was scraped before it:
Security Benefit Life Insurance Company holds 100 % of Franklin BSP Realty's
Series H, and in the rebuild of 2026-11-12 its node (EDGAR spells it "… Co
/Ks/", found by the name key) was written 21 minutes after Franklin BSP's
scrape, which found nobody — a guard on the populated dev database had counted
the edge. The pass over the finished graph does not depend on the order, and it
reads the table of every company an open 13D/G or table holding points at, not
only the scrape targets (user, 2026-11-13): a company known only as some
holder's 13D/G issuer has few statements in the graph, and its table names the
rest. Measured on dev (2026-11-13, read-only): 956 companies, 654 with a table,
about 1,100 holdings written (BlackRock about 310, Vanguard about 180), about
450 rows covered by a statement, 660 not resolved; about 260 holders are new
nodes, each an exact EDGAR registrant written by its CIK.

**What is read** (`proxy_statement.read_holder_table`): every row with a
percent, each percent column under its header — the **largest stated class
percent** is the stake, with its class (`share_class` "Class A", from the
column's own header, a spanning header above it, or the shares column left of
it as Molson Coors' "Class A Shares | Percent of class" — "Class of
Securities" and the footnote mark of "Percent of Class 1" name no class, a
numbered class does only with its security after it, "Class 1 Common Stock";
item 113). A **preferred class beside common stock is not the stake** (item
116): the common percent is beneficial ownership and already counts the shares
the preferred converts into — QXO's Jacobs Private Equity II, 35.7 % of the
common and 90.0 % of the Convertible Preferred, holds 35.7 %; the 90, stored
without a class, summed with Vanguard's 7.8 to 102.3 %. A row that states a
preferred only keeps it (Security Benefit Life, 100 % of Franklin BSP's Series
H). A **total over every class** is a security of its own, not the preferred
left of it: Victory Capital's "% of Total Capital Stock" (Amundi: 4.9 % of the
common, 27.8 % of the capital stock → 27.8, "Capital Stock"), Arbor Realty's
"Total Shares of Voting Stock" (Arbor Commercial Mortgage: 1.3 % of the common,
64.8 % of the Special Voting Preferred, 6.2 % of the voting stock → 6.2). In a table with a **column per security** every row's class is named, by
its kind where the header gives no letter ("Common Stock", "Convertible
Preferred Stock"), so the panel never adds a preferred-only holder to the
holders of an unnamed class (LENSAR: 100 % of the Series A beside 8.4 and 5.1 %
of the common); a one-class table names none, as the 13D/G holders of the same
class carry none.

**What a percent column is a percent OF** (findings item 117). A column that
names no security takes that of the shares column left of it (Molson Coors'
"Class A Shares | Percent of class") — but only inside its own group: a percent
under a heading that spans it is a percent of what that heading names. Units of
the operating company under an Up-C or an UPREIT ("LLC Units", "Partnership
Exchangeable Units", "OP Units") are a security of their own, and a heading the
reader has no word for, beside a group it has one for, is another security
named by its heading (Penguin Solutions' "Issued CPS"). Like a preferred,
neither is the stake of a row that also states a percent of the stock, and
either is kept, with its name, when it is all the row states. Read with the
class of the group to the left, Malibu Boats' own 98.6 % of the LLC was 98.6 %
of its Class A, SK Telecom's 100 % of Penguin's convertible preferred was
100 % of the common, and 3G's 90.7 % of Restaurant Brands' exchangeable units
was 90.7 % of the common shares.

**A class named per row.** A "Title of Class" column names the class of each
row instead: its cell stands beside the figures (Liberty Global, Lennar,
Forward Air) or alone on a row above a group of holders (Universal Display:
"Common Stock", then "Series A Nonconvertible Preferred Stock"). The class in
force goes in front of the percent column's header, so the row is read as a
table with a column per class is. Where a holder takes a row per class, the
name cell goes on below the name with "c/o …", an address or a title: a row
that brings a class the holder has no figure for yet continues that holder
when it has no name, starts with "c/o" or a title, ends in "&" or a comma, or
follows a row that already continued it. A NAME beside a new class is a new
holder (Lennar: GAMCO on Class B right above Vanguard on Class A). Before,
Liberty Global read as "c/o Liberty Global Ltd." 67.8 %, "Clarendon House"
13.6 % and "Chairman, Chief Executive Officer &" 22.2 %; now John C. Malone
holds 67.8 % of Class B. A "Title of Class" heading that spans the percent
columns is a heading over a column per class, not a class column (Universal
Health Services, LENSAR).

**A percent that is no stake.** A nominee table states the votes each director
got last year ("2025 AGM Votes in Favor (%)", NovaGold: every director at
85–99 %); a section heading states a threshold ("More than 5% owners:"). Neither
is a percent column. Only the stated FIGURE is set aside, though, not every header
that states one: "Percentage (* Less than 1%)" is the commonest note on a percent
column. While any header with a figure was refused, Whirlpool's director table read
no row and no record date, the statements pass (`write_statements_since`) began at
the filing day (2026-03-10) instead of the record date (2026-02-09), and the 13D
Appaloosa filed on 2026-03-03 — with its voting group of five — was not read
(findings item 142, 2026-11-22).
A section heading that stands in the class column, alone on its row
("Directors and Executive Officers"), is no class either.

**Where the header does not say it, the cells do** (findings items 139, 143, 144, 150;
`_percent_columns`, `_first_data_row`, `_is_address_line`). Four layouts the header
alone did not explain:

- *A voting-power column headed without "percent" or "%"* — Liberty Global's "Voting
  Power" (John C. Malone 30.3 %), Restaurant Brands' and Penguin Solutions' "Total
  Voting Power". It is a percent column when its figures carry the sign, in their own
  cell or the cell right of it ("30.3 | %"); a column of vote counts is not.
- *A row that opens with a date* — Whirlpool's 5 % holders table ("Schedule 13G Filed
  On | Name and Address of Beneficial Owner | …"). The first data row is found by the
  row's first cell that is no value, not by its first cell.
- *No header cell over the percent* — OneSpan's header is "Name and Address of
  Beneficial Owner | Amount and Nature of Beneficial Ownership" over "3,720,220 | (2) |
  10.0%". When the header names no percent column at all, one column of "n %" cells
  under no header cell, stated on two rows at least, is the percent of the class. Two
  such columns are not guessed.
- *The holder named above its address row* — "BlackRock, Inc." alone on a row, the
  figures on "50 Hudson Yards | 6,085,591 | 13.87%" below. The name row has no figure
  and was dropped; Dime Community's five holders were all written under their street,
  others under "Malvern, PA 19355" or "Hamilton, Bermuda HM11" (26 rows in nine of 663
  cached proxies). A figure row whose name cell is a line of an address from its first
  word takes the name that stood alone above it: of several such lines the first with a
  legal form or a footnote mark ("State Street Corporation (3)" over "State Street
  Financial Center"), else the last (an unknown heading, then the name). A known
  heading or a line ending in ":" ends what stood above; a cell that begins with a name
  and goes on with the address is the holder's own row; a number in front of a name
  with a legal form ("59 North Capital Management, LP") is no street.
- *A numbered table* — Ovintiv's "1 The Vanguard Group (1)", "2 BlackRock, Inc. (2)",
  "3 FMR LLC (3)" (findings item 151). The numbers are dropped only when the rows that
  begin with one count 1, 2, 3 … in the table's order, two of them at least: a number
  alone does not tell a row's from a name's ("65 Equity Partners", "3M Company").
- *"c/o" is an address, not a group* (findings item 152) — "John C. Malone c/o Liberty
  Media Corporation" is cut to the name like "… and affiliated entities" is, but the
  stake stays the person's own: it was flagged a group's, and a group's stake is written
  on a company only, so eight such holders of 663 tables (Malone at three issuers,
  Tilman J. Fertitta at Wynn, Peter R. Kellogg) were never written. Where the street is
  cut first, the "c/o" left alone at the end goes too ("Patrick W. Galley c/o").

A voting-power column
is `voting_power_pct`; the table's **record date** ("Shares Beneficially Owned
as of April 2, 2026" in the header, else "as of …" in the text before it) is
the start, as a lower bound (`since_basis` first_reported) and `event_date`.
The edge carries `filing_type` "DEF 14A" or "10-K/A", `read_from` table, the
filing as `source_url`. Skydance's header row ("Name of Beneficial Owner |
Shares | % | Shares | %") was once taken for the first data row — "%" looked
like a figure — so the table read as none; a data row's figure has a digit.

**Which rows are written** — the holder must be named strictly, since proxies
name loosely ("MUFG", "Vanguard", "GAMCO Investors, Inc. One Corporate Center
Rye, NY"): the address, footnote marks and "Entities affiliated with" are cut,
"A/B" is two names ("Warren E. Buffett/Berkshire Hathaway Inc."), and then

1. one Entity of exactly that name or name key, else
2. for a name with no legal form, one Person of exactly that full name, else
3. an EDGAR registrant of exactly that name (`_browse_index` + `_exact_registrant`),
   written by its CIK.

A person is never minted from a proxy's spelling, and a group row ("Entities
affiliated with X") is written only as the company X, never as the person —
the stake is the group's. Two nodes of the name → none (no guess). The fuzzy
resolver the measurement first used put MUFG's 24 % of Morgan Stanley on
"Morgan Stanley MUFG Securities Co., Ltd.".

**Which rows are not written:**

- a row under 5 % (the directors' "*" rows);
- a **registered fund's** table (`is_registered_fund`: it files N-CSR, NPORT-P
  or 485BPOS) — Europacific Growth Fund's proxy lists who holds each share class
  of record: IRAs, pension plans, "Individual Investor";
- a **block several rows share** (`_shared_blocks`): the same percent of the
  same class on several rows adding up to more than 100 %. Skydance lists Harbor
  Lights and David Ellison (deemed, as its controller) both at 100 % of Class A —
  written once, on the one company; Molson Coors lists four rows at 96.2 % of
  Class A (the Coors and Pentland sides of the voting trust) — written on none,
  the table does not say which holds it (the item-111 rule: one block, one owner);
- a pair a **13D/G statement** speaks for: one open, or one that ended on or after
  the table's date — Berkshire's 13G/A on Pool closed 2026-03-31, after the
  table's 2026-03-26 filing, and the table must not reopen it; a statement that
  ended before the table says nothing about it (Vanguard on Sirius XM);
- a holder those statements name otherwise — their holders' names, aliases and
  controlling parents, and the open statements' reporting persons
  (`covers_row`, findings item 214: the names agree in the word that says who
  the holder is — a company's leading word, a person's surname. Not the one
  shared word that keeps a statement open, `named_in_table`: by it 26 rows on
  dev were left out for a word like "acquisition", "asset" or "insurance" —
  "ML Acquisition Company, LLC", 82.6 % of Camping World's Class B, for
  Crestview's reporting person "CVRV Acquisition LLC". Nor the whole name: that
  would write "Vanguard Group" beside the Vanguard units that file in its place
  at 180 companies. The pass that looks a row up in EDGAR's index first
  (`write_older_statements`) judges by the same rule);
- a holder that **left after the table** (findings item 116): the reporting
  persons of a 13D/G statement filed since the table that reports no position
  (`exited`, from `write_statements_since`, below). MiniMed's proxy of
  2026-08-21 names Medtronic with 89.86 %; the split-off closed on 2026-10-15
  and Medtronic's 13G/A of 2026-10-16 states 0 % — unread, so the row was
  written beside FMR's 13.5 % and Capital Ventures' 7.8 %, 111 % together.
  Matched by the whole name (`_same_holder`), not by one shared word: Vanguard
  Capital Management is another filer than The Vanguard Group, whose exit it
  follows.

**The statements filed since the table** (`write_statements_since`, findings
item 116, the user's choice of 2026-11-14). The graph holds the 13D/G
statements of the companies it scraped; the whole-graph pass
(`close-absent-from-table`) reads the tables of companies nobody scraped — a
node only as some holder's 13G issuer. For each of them the pass first reads
the statements filed after the table's record date and writes them exactly as
the issuer's own scrape would (`fetch_ownership_filings` given those filings,
`runner_sec._write_ownership_filings`): Charter's proxy of 2026-03-12 lists Liberty
Broadband (29.07 %) and The Vanguard Group (7.26 %); since then both state
0 %, Vanguard Capital Management reports 7.31 % and Cox Enterprises 28.7 %.
The filings come from the submissions document the pass already holds — it
lists the filings a company is the subject of beside its own — or, where its
recent list does not reach back to the table (a bank's thousand newest filings
span days), from the 13D/G feed; one request per statement. An exit read this
way closes nothing by itself (the older holding it ends was filed before the
table and is not read): its persons are handed to the table writer, which
leaves their rows out. Not for a registered fund; the issuer's own scrape,
which has just read every statement, does not do it. Measured on dev
(2026-11-14, read-only): 634 companies with a table (funds apart), 4,238 statements filed since, read
in 25 minutes; 2,399 holders, 1,374 of them not in the graph before (Vanguard
Capital Management 256, Vanguard Portfolio Management 148, State Street 83,
BlackRock 78), 518 newer than the edge the graph held, 448 the same, 59
already ended; 546 reporting persons with no position (The Vanguard Group
276), which keep 167 table rows from being written.

**Precedence.** Over a Form 4 count the table wins — beneficial ownership, not
of record (user, 2026-11-10): the table's claim (filing family `def14a`, with a
stake) makes `stated_by_13dg` true, and the Form 4 reader yields to it as to a
13D/G. A 13D/G statement filed later takes the pair over. `proxy_write`
(voting power, manual) leaves a holding the table wrote alone — a voting-only
claim under the same key would erase the stake.

**The end.** A newer table that no longer names the holder ends the holding on
its date (`close_absent_from_table`, `until_reason` not_in_issuer_table); the
table that wrote it never does.

**Not after a scrape that lost its owners (findings item 156).** "No statement
covers this holder" is read off the statements the scrape has just written. When
the issuer's list of 13D/G owners was lost to the network (`failed_sections`
holds `13D/G owners`, the run is `partial`), none were written and every holder
of the table looks uncovered. Morgan Stanley's scrape of 2026-11-24 timed out on
page 5 of that list: the proxy's "BlackRock, Inc." was written from the table,
and the retry then read the 13G/A from BlackRock Finance — BlackRock twice.
SmartStop's three table holders (2026-11-25) were taken over by their 13G/As in
the retry and left their DEF 14A claims without an edge. So the issuer's own
scrape applies its table — the holders and the closes — only when it read its
owners (`runner_sec._owners_were_lost`); the class ends, which do not depend on
them, are applied either way. The retry of a partial company applies the table,
and so does the whole-graph pass, which reads the statements itself.

**A table holder's own statement comes first (findings item 157).** For a company
nobody scraped, the whole-graph pass used to know only the statements filed
*since* the table (item 116). But a holder's yearly 13G/A is due in February and
the proxy follows in March or April, so its newest statement is as a rule a few
weeks **older** than the table — and was never read. Measured on dev
(2026-11-26): of 525 holdings the pass had written "named in its DEF 14A, in no
13D/G" at 336 never-scraped companies, **501 were of a holder with a statement
of its own on that company** (BlackRock on Assurant: table 6.4 %, 13G/A 6.3 %;
Intel on Mobileye; Endeavor on TKO). The table row is the weaker reading — no
statement date, often no class, no co-filers — and where a controller reports
its vehicle's block the rows overlap: Newmark's table lists Cantor Fitzgerald,
L.P. (99.1 % of Class B) and CF Group Management (100 %), 199 % of the class,
while Cantor's 13D/A of 2025-10-06 names CF Group Management as its co-filer.

So before the table's rows are written, `write_older_statements` asks **who has
filed a 13D/G about the issuer** — one request to EDGAR's full-text index
(`_statement_filers`: `efts search-index?ciks=<issuer>&forms=SC 13D,SC 13G,SCHEDULE 13D,SCHEDULE 13G`), which
lists each filing with every party's CIK and name — asked for the base forms
only: the index answers a form with its amendments, and a list naming `SC 13G/A`
beside `SC 13G` returns the amendments alone, so every holder whose newest
statement is an original 13G was missed until 2026-11-28 (findings item 164:
Slate Path Capital's 11.7 % of Wolfspeed; 105 of 154 table-written holders); the 13D/G feed names no
filer, and reading an issuer's whole feed costs about 80 requests. Each holder
the table names that is found there (by its whole name, `_same_holder`) has its
newest statement read and written as a scrape of the issuer would; the row is
then covered, and a co-filer's row with it. Not asked when statements the graph
holds cover every row, and not by the issuer's own scrape, which has read its
statements. A statement filed after the table stays `write_statements_since`'s.
**`ciks=<issuer>` matches the issuer as subject and as filer**: an issuer that
files statements itself gets its own statements about OTHER companies back too —
State Street 5,091 hits, Bank of America 3,083, nearly all their own. Read as
"filers", those were the issuer's portfolio, and the 300 newest used up the cap
before a statement about the issuer came (findings item 166). A hit names no
roles; it lists the subject first, but that order is wrong in a few of a hundred
hits, either way (two 13G/As about Verisign list Macquarie Bank before it). What
holds is the hit's **SEC file number** — one per hit, the subject's: every
statement about Verisign carries 005-54923 since 2003. `_hits_about` takes as
the issuer's numbers those it opens at least as many hits of as it does not, and
keeps the hits that carry one. The cap of 300 counts those; at most 3,000 hits
(30 requests) are looked through for them, with a warning naming the issuer when
that did not reach the end.
An index that does not answer is not "nobody filed": the rows are held back
(`lost`) and the pass reads the table again at its end, as for a lost name
search. Cost, measured: 409 index requests for the 336 companies and about two
per statement read — roughly 1,500 requests a rebuild.

**The row's name ends where its address begins (findings item 164).** A table's name cell
often carries the holder's address. It is cut from the first number of a run — "717 5 th
Avenue", the ordinal's "th" set apart by a superscript, was cut at " 5 th" and left "Slate
Path Capital LP 717" — and from "P.O. Box", whose number follows the words (`_ADDRESS_RE`).
A name with such a tail matched no statement filer and no EDGAR registrant, so the row was
not written at all: 11 of the 723 tables read on dev (2026-11-28) had one.

**A holder whose newest statement is an exit is not written from the table
(findings item 159).** A proxy's 5 % row quotes the holder's own statement. The
Vanguard Group's 13G/As of 2026-03-26 and -27 report 0 % — its holdings went to
Vanguard Capital Management and Vanguard Portfolio Management — yet Lexeo's proxy
of 2026-04-15 still lists it at 5 % "based on … a Schedule 13G filed … on January
30, 2026", Dave's quotes one of July 2025, QuantumScape's one of February 2024.
The exit was filed before the table, so the statements since never read it, and
`write_older_statements` read it and dropped it: 17 tables in the rebuild of
2026-11-26b wrote Vanguard from the proxy. The issuer's own scrape did the same
(Sirius XM: its scrape closed Vanguard's 13G/A at the exit, then the DEF 14A
wrote "VANGUARD GROUP INC 5.4 %"). Now the reporting persons of the exits read —
by `write_older_statements`, and by the issuer's own scrape (`ownership_exits`,
with their filing dates) — are not written from the table, as those of the
statements since are not (item 116). An exit counts for a year and some weeks
before the table (`EXIT_WEIGHT_DAYS`, 410): a 5 % holder amends within 45 days of
each year's end, so an older exit is not its last word — Anson Funds' exit of
2021 is the newest statement EDGAR's index lists on Genius Brands, whose proxy of
2026 quotes Anson's 13G of 2026-02-17. A holder with an open statement is covered
before any of this is asked.

The other table-written holders the rebuild left (about 145 of 168) filed no
statement on that issuer at all, by EDGAR's index: Vanguard Capital Management
and Vanguard Portfolio Management (new in 2026), BlackRock, Inc. under its new
CIK 2012383, State Street, Dimensional — the table is all there is.

**A holder nobody looked up is not a holder EDGAR does not know (findings item
155).** A table holder with no node is looked up among EDGAR's registrants by
its exact name; a name the bulk list does not answer goes to the live index.
When that request is lost — Wu-Wallace Family Trust on Figma and SailingStone
on Compass Minerals, two read timeouts in the rebuild of 2026-11-24 — the
holder used to be counted `unresolved`, like a name EDGAR has no registrant
for, and nothing said the table had a holder nobody had looked up.
`write_table_holders` now counts it apart (`lost`: the lookup ran inside its own
`collect_lost_requests`, which hands the loss on to the scrape's count), and the
callers act on it:

- the whole-graph pass (`close-absent-from-table`) reads such a table once more
  when it is through — minutes later — and prints one line per company: how many
  holders were not looked up, what the second reading wrote, and what is STILL
  NOT LOOKED UP; the command's last line counts those;
- the issuer's own scrape ends `partial` with the section `ownership table`, so
  the retry of partial companies takes it up, as for any lost section.

**Measured 2026-11-12** on the 64 scrape targets with a table (read-only
guard): 204 rows of 5 % or more; 187 covered by a statement, 5 shared, 11
unresolved (MUFG, GAMCO's two spellings, the Johnsons of Franklin under their
Form 4 spelling, three group rows, LifeStance's "Parties to the Stockholders
Agreement", Better Home's BHFHC Distribution Trust, Skydance's Harbor Lights and
Gerald Cardinale), one fund; **4 written** — BlackRock on Bank of America (6.9 %)
and State Street (8.99 %), Vanguard on Sirius XM (5.4 %), Security Benefit Life on
Franklin BSP Realty (100 % of Series H). Harbor Lights itself stays unwritten:
EDGAR still names CIK 913264 "NATIONAL AMUSEMENTS INC /MD/", so no registrant of
that name exists and the graph has no node for it.

## The table's footnotes — kept, and read by a model (`proxy_footnotes.py`)

An ownership table lists the same shares more than once — a person and the company they
control, a subsidiary and its parent, two co-trustees — and only its footnotes say which rows
are one block. Warner Music's Class B reads 99.8 % + 99.3 % + 33.3 %. Two rules that tried to
tell without reading the footnotes were measured and rejected (one dropped an independent
holder in 8 of 28 tables; findings items 116(a), 134, 161, 163). So a language model reads
them, behind four locks (the user, 2026-11-28/29):

1. **The model proposes, code checks** (`proxy_footnotes.check`). Each relation — "row B's
   shares are counted in row A" — carries a quote. It stands only when both names are rows of
   the table in question, the quote is word for word in the text **after** the table (a table
   row proves nothing: two rows of equal share counts are a hint, not a statement), and extent
   and grade are of the vocabulary. The model writes no holder, no percent and no edge.
2. **A minimum model.** `FOOTNOTE_MODEL` (default `claude-fable-5-2`) is the one asked; an answer
   is *used* only when its model is at least `FOOTNOTE_MIN_MODEL` (default `claude-opus-5-5`) —
   ranked by family (Haiku < Sonnet < Opus < Fable/Mythos), then version; a model of no known
   family is never used. Each answer records its model, the prompt version it answered and who
   asked (`by`), so answers from other askers can be held to the same bar later.
3. **Nothing is asked twice, and nothing is asked by a scrape.** Every table the table pass
   reads leaves a record in the shared bucket, `footnotes/{cik}/{accession}.json`: the rows as
   read, the tables as text, up to 40,000 characters of what follows them, and every answer —
   **whether or not a model is ever asked** (a better model can read them later). A rebuild
   reads the bucket and spends no token. The model is asked by `manage.py proxy-footnotes`
   only, and only about a table one class of which adds up past 100 % (`over_100`, over the
   rows the writer would write) that has no answer by that model to the current prompt.
4. **A token budget** (`footnote_model.py`). Every request is paid for, so each passes two
   limits first: `FOOTNOTE_TOKENS_PER_RUN` (default 500,000, in + out, one run of the command;
   `--token-limit` for one run) and `FOOTNOTE_TOKENS_PER_MONTH` (default 2,000,000, per calendar
   month UTC, counted in the bucket: `footnotes/_usage/YYYY-MM.json`, written after every
   request). A request is sent only when its **worst case** fits both — the text sent at three
   characters a token, plus an answer as long as the request allows (16,000 tokens) — so a
   limit is never passed, and the pass stops there (exit 1, "stopped: the token limit per …").
   What the API reports is what is counted, also for an answer thrown away (a refusal, one cut
   off: the SDK's `messages.parse` raised on a cut-off answer before the count could be read,
   so the call is `messages.create` with the schema and the JSON is validated here). With the
   bucket off, a ledger that is not JSON, or a ledger that could not be written, nobody is
   asked. `--dry-run` prints the open requests and their worst case; every run ends with what
   is left. These are a second line: the hard limit is the spend limit of the API account.

A relation is graded **`stated`** (a footnote says it outright, naming both parties) or
**`inferred`** (the model joined a footnote with a matching share count or percentage, or with a
party it does not name — Blavatnik's "entities over which Len Blavatnik … exercises … control").
Its extent is `full`, `same_block`, `partial` or `unclear`.

Measured on 25 tables over 100 % (2026-11-22/28, by hand against the filings): Claude Fable
found 45 relations twice running, identical in all 25 tables, none wrong; Claude Opus 40, the
same 40 twice; Claude Sonnet 33 and 36, missing six and quoting table rows for two — hence the
minimum. The production prompt (version 2, with the grade) gave 49 relations, none dropped by
the check, 24 stated and 25 inferred. Not resolvable from the text: a link stated only in a
director's biography far from the table.

What is sent is public filing text, which names people: Anthropic is a processor (record of
processing, pamten-legal). A refusal, a cut-off answer or an API error stores nothing — the
table stays as filed.

**What the answers do** (`sec_writer.mark_counted_in`, `proxy_footnotes.counted_in`). The table
pass — the issuer's own scrape and `close-absent-from-table`, so every rebuild — reads the
filing's record from the bucket after it wrote the table's holders, and puts the relations in
force on the holders' open edges: `counted_in` (the other owner's id), `counted_in_extent`,
`counted_in_basis`, `counted_in_quote`, `counted_in_via`, `counted_in_model`,
`counted_in_source_url`, `counted_in_read_from` (`table`). No model is asked there, and a table nobody asked about marks nothing.

- **Only `full` and `same_block`** relations are applied; `partial` and `unclear` stay in the
  bucket.
- **A row is an owner by a strict match only**: the node the table pass wrote it on, the node of
  the statement that covers it, or a statement holder of the same whole name (`_same_holder`).
  For a person the same whole name includes another spelling of it (findings items 215, 220):
  where the strict match finds nobody, the row goes to the one person holder the proxy's name
  stands for by `sec_roster.match_owner` — the matcher the proxy's seats use: the surname and
  the first name or a nickname of it ("Jeff T. Green" ~ "Jeffrey T. Green", whose 50.2 % of
  The Trade Desk's votes the table states), degrees and a title tail left out, a middle
  initial and a "Jr." deciding where two holders answer. Another given name is another person
  (Sarah and Steven Conine); a company that bears a person's alias is not asked.
- **The nearest owner above**: with no node for a row in between, the link runs through it
  (`counted_in_via`), on both footnotes' words; the chain is `inferred` once one link is.
  Warner Music's EH is inside AIEH and AIEH inside Len Blavatnik's row: without a node for
  AIEH, EH is counted in Blavatnik's.
- **A mark no longer true comes off**: one from an older table always; one from this table when
  its record was read and no longer says so; never one another holder's statement put there
  (`counted_in_read_from = "statement"`, below). A bucket that did not answer changes nothing.
- **The stake stays as filed.** The total (`routers.search._looked_through`) leaves out a holder
  marked as counted in another *listed* holder with a stated stake of the same security that is
  not smaller (one point of tolerance: the rows can be of different days); of holders counted in
  each other in a ring, the largest stays. The rebuild kit's over-100 % check sums the same way,
  and its snapshot lists the marked holders (`counted_in`). The holder stays in the list with its
  own percent; the profile's `ownership.counted_in` names each one left out and the owner whose
  stake counts it (`[{owner, in}]`, ids), so the panel says on the row why the total is lower
  than the rows' sum. A marked holder that IS added (a partial overlap, a larger stake, the
  other owner not listed) is not named there.

### The same shares in several holders' own statements

A holder's statement of beneficial ownership counts every share the holder can vote or sell,
whoever else reports it too — and no table sets these holders side by side. América Móvil's
CEO files a Form 3 whose row "By Spouse" is 29,762,794,676 Series B shares; its footnote says
they are the Control Trust's 17,742,515,522, Control Empresarial's 10,933,355,873, GFI's
196,009,735 and his spouse's own. Those three holders file their own statements, and the
Series B added up to 103.3 %. At Dick's Sporting Goods three Schedules 13D each count
Overbrook235 LLC's 12,056,390 shares (findings items 134(3), 170). The footnote reader above
reads ONE filing; `app/scraper/statement_overlaps.py` reads the statements themselves, with the
same model, minimum, budget and bucket.

**Which companies are looked at** (`find_cases`; no model is asked about the rest). The holders
are the open, non-stale edges with a stated percent from a Schedule 13D/G or an ownership form
(Forms 3/4/5), 0.1 % and more, by security:

- **`over_100`** — one security's holders add up past 100 %: all of them, the largest twelve.
- **`count`** — one holder's share count (10,000 and more) stands, as a number of its own, in
  ANOTHER holder's insider statement (a Schedule 13D or a Form 3/4/5; not the same filing): the
  holders such findings connect. Dick's adds up to less than 100 % and is found this way. An
  institution's 13G is not searched: it never names an insider's block.

On dev (2026-11-29) that is 4 cases among 780 companies — América Móvil, Dick's, INR NewCo,
Symbotic — after reading the insider statements of every company with two holders (two minutes
from our copy of the filings).

**What is sent**: the primary document of each holder's statement, as text (`statement_text`) —
a structured filing one `field: value` line per field, footnotes and remarks as lines of their
own; an older one its running text; 20,000 characters at most. **Addresses, phone numbers,
signatures, the filer's EDGAR credentials and the notification contacts are left out**: they say
nothing about who owns what, and a Form 3 carries a person's address.

**The check** (`check`) — a relation "A's shares are counted in B's" stands only when:

- both names are holders in question, standing on **different** statements (one filing gives
  each of its filers its own count);
- the quote is word for word in **one passage** of one statement — one line of a structured
  filing, so no quote runs from one field into the next — and is prose, not a line of figures;
- the share counts bear it out: for `full`, A reports no more shares than B (1 % of tolerance)
  **and A's count stands in B's statement**; for `same_block`, the two counts are one.
  Carlos Slim Domit's Form 3 says he "may be deemed to beneficially own the Series B Shares
  held by" Control Empresarial; his count is a fifth of theirs, and the relation is dropped.

Measured on dev's four cases (2026-11-29, Claude Fable, one answer each): América Móvil — the
Control Trust, Control Empresarial and GFI inside the CEO's count, stated, and four relations
about the Slim sons dropped by the counts; Dick's — Overbrook235 inside both persons' counts,
stated, and the two persons overlapping each other `partial`; INR NewCo and Symbotic —
independent (each statement counts the filer's own exchangeable units, Rule 13d-3(d)(1)).

**The record**: `footnotes/statements/{digest}.json` — the holders (name, percent, count, form,
statement), each statement's text and every answer; the digest is of the holders' names and the
accessions of their statements, so it outlives a rebuild's new node ids, and a holder's newer
statement is another case. `footnotes/statements/_index.json` names the cases kept. The model
is asked by **`manage.py statement-overlaps`** only (`--dry-run`, `--company`, `--limit`,
`--model`, `--again`, `--token-limit`; it needs the scraper flags, it reads EDGAR).

**What the answers do**: **`manage.py mark-statement-overlaps`** — a finishing step after the
scrapes (`app/finishing.py`, last, after `mark-stale`), no model and no EDGAR — puts the
`counted_in*` mark on the inner holder's open edge, with `counted_in_read_from = "statement"`
(the table reader writes `"table"`), and takes off every statement mark no stored case supports
any more. A relation is in force only while BOTH holders still stand on the statements the case
read (found by name and accession): a holder who files again, or sells, takes the relations
about it out of force, and the next `statement-overlaps` run makes the new case. A holder
inside several others is marked as counted in the largest. Each reader sets and clears only
its own marks; where the issuer's own table already says where a holder's shares are counted,
the table's mark stays. With the bucket off or unreadable no mark is touched.

Not solved by this: two holders whose counts overlap only in part (Dick's two persons, who
share the trusts' 12,056,390 shares and each hold a few of their own) — `partial` is stored,
and the total still adds both.

## Industry — the filer's SIC code

EDGAR assigns every filer a Standard Industrial Classification code, in the
submissions document as `sic` and `sicDescription` ("3711", "Motor Vehicles &
Passenger Car Bodies") — the same document the name, former names, LEI, country,
address and website are read from, so it costs no request. `fetch_filer_sic`
reads it and the runner records it (`_record_sec_industry`) for every entity it
upserts with a CIK: the target, its 13D/G investors, a holdings scrape's filer
and subjects. The statement keeps the SEC's own title; the NACE Rev. 2 node
beside it comes from the bundled crosswalk (data-model, *Industry classification*
— a 1987 SIC code reaches NACE through NAICS and ISIC, so a catch-all like 7370
stops at a section while 3711 reaches class 29.10). The SEC's list uses rounded
group codes (3250 for the 325x industries) and a few codes of its own that no
industry classification has — 6770 blank checks, 8880 ADRs, 8888 foreign
governments — which show the SEC's title and no tree. `manage.py
backfill-industry` (or `POST /scraper/backfill-industry`, called by the scrape
scripts after their passes) fetches the code for every filer that has a CIK and
no statement — a filer scraped before this existed, or one whose CIK arrived
other than through its own scrape.

A CIK can have no filing list at all. EDGAR gives one to every reporting person
of a joint 13D/G, and a holding vehicle that never files as the primary filer
has nothing under it: data.sec.gov answers 404 for its submissions document and
the company search says "No matching CIK". Alibaba ZT Investment Limited, a
reporting person of Alibaba's 13D on ZTO Express, is one; a rebuild has about
ten (ValueAct Strategic Global Master Fund, The Goose Pond Trust, SB Energy
Global Holdings …). The fill writes the day on the node
(`Entity.sec_no_filer_record_at`) and leaves it alone for
`industry.NO_FILER_RECORD_RECHECK_DAYS` (90) days, then asks again — such a
vehicle can start filing, and a CIK that has a filing list again loses the mark.
Only a 404 marks; a 429, a 5xx or a timeout is a failed request and is asked
again at the next fill (findings item 210). The summary counts both: "N CIK(s)
newly without a filing list of their own, M left alone until their recheck".

## Request Budget per Company

| Step | Requests |
|---|---|
| Tickers file (cached per process) | 1 (first company only) |
| Company browse Atom feed | 1, up to 10 pages for a company that files SC 13s itself |
| Filing index pages (up to 20 investors) | up to 20 |
| Primary documents for stake % (top 5) | up to 5 |
| Submissions JSON for executives | 1 |
| Form 3/4 XML documents of the last 15 months (up to 60 insiders) | median 15, up to 300 (cached) |
| Form 3s past the cap, for seat start dates | up to 40 (cached) |
| Older index pages + their Form 3s, while someone is undated | up to 3 + 60 (documents cached) |
| The proxy's roster: the table filing, the issuer's owner list, per missing director a submissions JSON and their Form 3s | 2, then usually 2–4 per director (Berkshire 32, Tesla 15) |
| 8-Ks with Item 5.02, for departures | up to 12 (cached) |
| Person-centric pass: per person without a holding (up to 15), 1–2 name searches (none with the bulk name list, see below), then per candidate (up to 5) a submissions JSON and up to 20 Form 4s | usually 3–4 per person (documents cached) |
| **Total (typical)** | **~40–50** |

At 0.12 s per request this takes roughly 5–8 seconds per company, in addition
to the Wikidata scrape.
Add about 10 s for each request sec.gov leaves hanging (about 1 in 30; see
"Stalls and the one retry" above).

### A filer's record, once per scrape (findings item 135)

The submissions JSON (`_submissions`) is the record every reader starts from: the
filer's name, former names, address, SIC code and its recent filings. A scrape read it
again and again — a holder's scrape asked for its own record once per holding (Bank of
New York Mellon's 87 times, Berkshire Hathaway's 70). Measured over 48 targets on
2026-11-23: 1,155 requests, 774 of them a filer's record for only 111 filers; 663 had
been read a moment before in the same scrape (median 0.2 s apart), 6 in another
company's. That was 57 % of all the scrape's requests.

`one_filer_record_per_scrape` is a memo that lives for one scrape: inside the block a
record is requested once and handed out again. The runner opens it around a company's
scrape and its writer together; `scrape_company` opens it for any other caller; nested
blocks share one memo. It ends with the scrape, so the next one reads every record anew
— a cache that outlived the scrape would serve it the earlier one's `filings.recent`
and miss what was filed since, which is why the record is cached nowhere else. A failed
read is not kept. Every reader goes through `_submissions` — or, when it fetches with
its own module's `_get` (the Exhibit 21, Form D, acquisitions and proxy readers),
through `_filer_record(cik, get)`, the same path with the reader's fetch. One that
builds the URL itself passes the memo by; a test reads every scraper module for it
(the first version read `sec_edgar.py` alone, and four readers beside it did).

**A pass over the whole graph keeps the records it used last**
(`filer_records_for_a_pass`). Measured on 2026-11-24 by running the passes for a sample
against dev read-only: the pass that reads each issuer's ownership table and the 13D/G
statements filed since made 292 requests for 40 companies, 276 of them a filer's record
for 125 filers — the holders written at company after company (FMR's 20 times,
BlackRock's 19). Over its 974 companies that is more than half of a rebuild's 11,753
filer-record requests. `close_absent_from_tables` opens the block around its whole run.
It is bounded (`FILER_RECORDS_KEPT = 64`, the ones used last): a record takes 0.8 MB in
memory, BlackRock's 2.6 MB, and the pass meets some 1,700 filers; on the sample the
newest 50 saved 143 of the 151 requests an unbounded memo would. So a record is never
old either — it leaves a few companies later — and the block ends with the command.
Never opened around a server's life. The sample with the block: 148 requests, the same
result. **Reading a subsidiary list** (`run_sec_ex21`, `run_sec_ex21_history`) opens the
scrape's memo for one company: 35 requests for 12 targets became 14.
Not covered, each one read per company and command: the class-end pass (971 issuers, the
same ones the table pass reads next — a second command, another process) and the
industry fill (one record per filer without a SIC code, 1,728 in a rebuild).

### The bulk name list (`sec_names.py`, findings item 135)

EDGAR publishes every name it knows a filer by — companies and people, current
and former names — as one file, `Archives/edgar/cik-lookup-data.txt`: about a
million "NAME:CIK:" lines, 40 MB, rewritten daily. Where `SEC_NAME_LIST_DIR`
names a directory, a **person's** name search and a **company's exact-name**
search are answered from it instead of browse-edgar: no request, and nothing
to lose when the search page changes (item 132 lost every name search of a
rebuild).

- **The index.** The list is downloaded at most once in 24 hours (3 s) and
  written as a sorted file of normalised names (upper case, dots dropped,
  commas as spaces). A lookup is a binary search over the file through `mmap`:
  the process holds none of the names. Building takes ~5 s and ~325 MB for a
  moment. A failed refresh keeps the index at hand and is not retried for 15
  minutes; with none at hand the live search is asked.
- **The match** is the live search's: the surname-first form first ("DENHOLM
  ROBYN" for Robyn Denholm), then the name as given, each as a prefix ("Cook
  Tim" lists COOK TIMOTHY D — Wikidata names many people by a short form); the
  first that lists anybody answers, and the issuer check decides between the
  candidates as before. A name that is not a person's is left out: under
  "Gates Bill" the list holds only GATES BILL & MELINDA FOUNDATION, and its
  Form 4 about the issuer would have given Bill Gates the foundation's number.
- **Ten candidates, not five.** The list holds every filer of a name, the live
  search only those with a Form 4, so the right one stands further down (John
  W. Stanton: sixth of seven). A candidate with no Form 4 costs one request.
- **Measured** on 300 people of dev against the live search's answers: the
  live search finds the CIK the person holds for 87, the list for 95; the list
  answers 24 names the live search finds nobody for, and never the reverse.
  Requests for the names themselves: about 450 before, none now.
- **A company's exact name** (`sec_names.registrants_named`, read through
  `sec_lookup._exact_name_registrant`): the type-free pass of the name lookup
  and the lookup of a proxy table's holder (`_table_holder_node`) take the
  CIKs the list holds under the same name key — legal form, EDGAR's tag, case,
  accents and punctuation aside; the list is unaccented, so "Nestlé" is folded
  first. The live index cannot do this: it is a prefix match on EDGAR's own
  spelling, punctuation included — "Amgen Inc." with its dot lists nothing,
  "Walmart Inc" neither, and "Walmart" lists WALMART STORES alone. Asking
  without punctuation found 67 of 123 such names; the list finds them all.
  Three holds:
  - *The filer's current name decides.* The list holds former names like
    current ones (FRANKLIN RESOURCES INC is FRANKLIN TEMPLETON INC today), so
    a hit carries no name and `_exact_registrant` reads the filer's record.
  - *A list hit must file what the scraper reads.* The list reaches EDGAR's
    dormant duplicates the live spelling hid (T ROWE PRICE GROUP INC, five
    no-action letters, item 59).
  - *One that files nothing read is left to the live index*, asked for the
    name as written, as before the list: a fund that files Form D alone or a
    broker filing 13F notices is still the holder a proxy names (12 of 752).
  The two filtered passes (10-K, 20-F filers, the closest name) stay live: the
  list knows no form types.
- **Measured** (guard 2026-11-24) on the 752 holder names with a legal form in
  663 cached proxy tables, live search of 2026-11-23 against the list: the
  same registrant for 276, a registrant where the live search found none for
  156, none lost, and 4 moved to the record that files the holder's statements
  (Vanguard Group: the 13G filer, not its transfer-agent record; Ameriprise,
  Bank of Montreal, Merrill Lynch Professional Clearing likewise). On the 103
  scrape targets the tickers file does not answer: 102 the same, Vanguard
  Group moved as above; 104 name searches fewer.
- **Not from the list:** a remembered miss. The list is no source of graph
  data: it only says which CIKs a name may be.

---

## Limitations

- **Only US public companies** are on EDGAR. Foreign-listed companies (Volkswagen,
  Samsung, Nestlé, Alibaba, etc.) require a different data source.
- **SC 13G/13D covers >5% stakes only.** Smaller institutional positions are
  disclosed in Form 13F instead — covered by `manage.py sec-13f`, see
  *Quarterly Holdings* above. 13F has its own limits: quarterly with a 45-day
  lag, institutional managers over $100M only (an insider's personal stake
  never appears), and only securities on the SEC's 13(f) list.
- **Amendment deduplication is conservative.** The feed is read to at most 10
  pages and 100 opened filings, so an issuer's oldest amendments may be left
  unread; only the most recent filing per investor is retained.
- **Stake percentages for the 6th+ investor are not fetched** (capped at 5 to
  limit HTTP request count). The `stake_percent` field will be `null` for those.
- **Form 3/4 titles change over time.** The scraper reads the most recent
  Form 3/4 per insider, so a person who changed roles (e.g. VP → CEO) will
  show their current title, not their title at a given point in time — and
  their `since` only when their Form 3 was for that same seat.
- **Departures are closed only where EDGAR states them.** A "Former …" Form 4
  or an 8-K Item 5.02 naming the person; a director who simply stops filing is
  not closed, because silence is not a statement. A former insider whose
  "Former …" filing has left the 15-month window is not read at all: a fresh
  database keeps a departed officer only while that filing is in the window.

---

## Exhibit 21 — statutory subsidiary lists (`sec_ex21.py`)

Every 10-K carries Exhibit 21 ("Subsidiaries of the registrant"): a name +
jurisdiction table, the statutory answer to "who does this company own". Foreign
private issuers file the same table as Exhibit 8.1 of the 20-F. This replaced
the role Wikidata's community subsidiary lists played before they went
claims-only.

**Pipeline** (`manage.py sec-ex21 <company>`, `run_sec_ex21` in the runner):
submissions API → newest 10-K/20-F → filing index → the `ex21*`/`*ex8-1*` HTML
exhibit → a two-column table parse → resolve-or-create subsidiaries + OWNS
edges (`filing_type` `EX-21`/`EX-8.1`, `ownership_type: controlling`,
`source_date` = filing date, **no `since`**, `source_url` = the exhibit itself).

**An exhibit is a list as of a date, not a record of acquisitions.** It says which
subsidiaries the company holds at fiscal year-end, never since when; storing the
filing date as `since` made News Corp's FY2026 exhibit date all 200 of its
subsidiaries 2026 in the timeline. The writer's `filing_dates_the_stake=False`
keeps the date as the as-of `source_date` only; the same applies to 13F (a
quarter-end snapshot). A 13D/13G, due within days of crossing 5%, still dates its
stake.

**Finding the list** (all 135 CIKs of the dev graph swept on 2026-10-07: 14
filers that came back "no exhibit" now read, 0 lost, 4,228 → 4,879 subsidiaries;
three of the 14 — Matthews, Sirius XM, Shenandoah, lists without places — came
from readers removed again the same day, so 11 remain):

- **The filing index says which document is the list** (findings item 81,
  2026-11-08). Each filing's index page `{accession}-index.htm` declares every
  document's type; the candidates are the documents declared **EX-21.x** — and
  **EX-8/EX-8.1 in a 20-F**, tried first there — in the filer's order
  (`filing_documents`, `exhibit_candidates`). A document declared anything else is
  no candidate, whatever its name: Unilever's `a171-subsidiaryguarantor.htm` is an
  EX-17.1 guarantor list (the name rule offered it and missed the EX-8.1
  `a081-groupcompaniesappro.htm`), AB InBev's `dex215.htm` is exhibit 2.15. Until
  then the folder listing (`index.json`, names only) and filename patterns decided,
  and 281 of the 3,638 10-Ks of 2026 Q1–Q3 that carry an EX-21 (7.7 %) named it so
  that no pattern found it: one filing agent numbers every exhibit
  `ex_864720.htm` (206), Workiva writes `len-20251130x10kxexh21.htm` (53, Exelon's
  eight lists among them), VIAVI `…ex2x211xsubsidia.htm`, AMD `exh_21-10kfy25.htm`,
  APA `…apalistingofs.htm` — each read `no_exhibit`. Through the new code on every
  10-K and 20-F of 2026 Q1–Q3 (7,400): 215 10-Ks and 19 20-Fs gain a list (10,159
  rows), none loses one or switches to another document. Dev targets that gained
  their list: Lennar (1,175), VIAVI (44), Better Home & Finance (33); Unilever's
  EX-8.1 is now the candidate but reads no rows (a layout, findings item 82). The index page is
  an Archives file and cached like the documents, so the request it costs replaces
  the folder listing's. A list declared under another number (Yatra's "EX-10.8") is
  still not read.
- **Filenames as filing agents write them** — the fallback when the index page
  cannot be read: `ex21`, `ex-21.1`, Workiva's `meli-20251231xexx2101` (exx =
  exhibit, 2101 = 21.01), and on a 20-F `ex8_1`, `dex81`, `xex8d1` or Embraer's bare
  `xex8` (an `8` running on into another digit, `ex85`, is not 8.1). The content
  still decides between candidates.
- **One subsidiary per paragraph, no table** (Alibaba's Exhibit 8.1, "… Co., Ltd.
  (PRC)"): read as "Name (Jurisdiction)", the last bracket being the place, under
  the content gate a headerless table meets.
- **Several subsidiaries in one table row, one paragraph each** (2026-10-28). HubSpot
  puts ten companies in one row: ten `<p>`s in the name cell, ten in the
  jurisdiction cell, paired by position. The cell's paragraphs were joined with no
  separator, so the row read as one company "HubSpot Australia Pty LtdHubSpot
  BelgiumHubSpot Canada Inc." in "AustraliaBelgiumCanada" and 14 of 15 were lost
  (NexPoint's glued names reached dev as nodes; Cellectis' row held the header and
  both subsidiaries and read nothing). The row is split when every non-empty cell
  has the same number of paragraphs and a later cell's paragraphs, the first
  excepted (it may be the header), all map to a country. That place test keeps
  a two-line header one row (Herc: "JURISDICTION OF / INCORPORATION", JPMorgan:
  "Organized Under / The Laws Of"), and a name wrapped beside one place stays one
  company (Chubb). Any other cell joins its paragraphs with a space, so
  "USA(Pennsylvania)" now reads "USA (Pennsylvania)". Measured on the 829 cached
  exhibits: six gained rows (HubSpot 1→15, NexPoint 123→137, Lazard, Phibro, and
  the 20-F lists of Cellectis 0→2 and ESG 3→4); 20 Chubb/DaVita lists changed
  only in spacing. A place that starts like a header word ("State of Delaware,
  United States") is no longer dropped as noise.
- **A list grouped under country rows** with no jurisdiction column (AB InBev:
  "Name and registered office | % economic interest", a row holding only
  "Argentina", then "Cerveceria … - Charcas 5160 - Buenos Aires | 61.63%"): the
  country row is the jurisdiction, the registered office after " - " is cut off, the
  stake is read; reading stops at a heading or header about **associates, joint
  ventures or the equity method** — held, not controlled.
- **Measured on all 1,012 20-Fs filed in 2026** (2026-10-07), where a 20-F puts its
  list: an exhibit file 51 %; **an earlier filing it incorporates by reference** 19 %;
  an exhibit file the parser could not read 7 %; a filename the patterns missed 4 %;
  the main document (a note or Item 4.C) 3 %; nothing found 13 %. Through the code
  after these fixes: **702 of 1,004 filers read (70 %, from 51 %)** — 562 from an
  exhibit file, 136 from an earlier filing, 4 from a note — and after the layouts
  below 769 (77 %), 15,945 → 17,781 subsidiaries; every list read before was
  compared name by name: none lost, 46 gained the stake they state, the rest
  lost junk (row numbers as names, dates or "100%" as places). The 769 include
  the readers removed again; without them the full set is not yet re-measured
  (of the first 302 filers, 16 of 217 lists came from the few-filer readers and 6
  from the one-per-line reader).
- **No exhibit file, the list elsewhere**: what the 20-F's exhibit index says under
  8.1 decides (`list_from_main_document`, the latest filing only — a main document is
  ~10 MB, so `sec-ex21-history` does not do this):
  - **a note of this filing** — "included in note 34", "set forth in Note 26", "see
    Note 2", "incorporated by reference to Note 3 … filed with this Annual Report".
    The note is found by its heading (the last one; a contents page comes first) and
    read up to the next note; `source_url` ends `#note-34`. Notes hold other tables
    too, so the list must map to places for **90 %** of its rows: Novartis' note 31
    read the city column ("East Hanover, NJ", "London 5") — dropped, not stored.
  - **an earlier filing** — "incorporated by reference to Exhibit 8.1 of our Annual
    Report on Form 20-F filed on March 29, 2018", "Exhibit 21.1 to our Form F-1 (File
    No. 333-286211)", a table row "20-F 001-41316 8.1 March 9, 2023", a footnote mark
    "(21)" read through to the footnote, an accession number. Resolved on the
    submissions API: by accession; by form and date (± a day; a numeric date both
    ways, 05/03 being May 3 or March 5; "the year ended …" against the report date);
    without a date by form and file number. The original before an amendment.
    **The edges carry the earlier filing's date** — the list describes the group as it
    was then (the user's call, 2026-10-07) — and the run result and log name the
    current 20-F that re-affirms it (`confirmed_by` / `confirmed_on`). An F-1's
    Exhibit 21.1 is written as `EX-21`.
  - not done: "Item 4.C Organizational Structure" (Sanofi, Toyota, Nomura — usually
    running text), renamed filers whose earlier filing sits under another CIK.
- **Places as filers write them**: "The Republic of the Marshall Islands" (only with
  "the" — "Republic of China" is Taiwan), "São Paulo – Brazil", "Panamá". A column
  headed "Date of Incorporation" is never the jurisdiction (Rezolve wrote 50 dates
  as places).
- **Lists the parser could not read** (2026-10-07, the 86 2026 20-F filers whose
  candidate files all read nothing — 61 real lists, the rest other documents; 51
  of the 61 read with the first version of the readers below, fewer after the
  few-filer readers and the one-per-line reader were removed):
  - **What the filer declared the file to be decides first.** Every EDGAR document
    opens with `<TYPE>`; one declared anything but `EX-8`, `EX-8.1` or `EX-21.x` is no
    list. Workiva names a 20-F's Exhibit 2.1 (the description of securities)
    `exhibit21descriptionofsecu.htm` — "ex21" to the filename patterns — and an F-1's
    `EX-8.2` is counsel's tax opinion.
  - **The column grid**: a header cell spanning several data cells (`colspan`) is
    matched to the cell that starts under it — TORM's "Jurisdiction of Incorporation"
    spans grid columns 3–8 while each "Denmark" is the third cell of its row, at
    column 6. A header printed over three rows (UTStarcom) keeps its columns: a row
    of labels counts as a new section's header only after data rows. A row number
    in the name cell ("1. YD Network …") is dropped, and so is a cell that only numbers,
    bullets or footnotes the row under the name column's span — Quaker Houghton's "Name"
    spans a cell of footnote marks ("*", "**", "+*") and the name cell, and the marks
    were read as the names: 11 rows named "+", the 129 "*" rows dropped as noise, an
    empty list (findings item 106, 140 rows since); a label spanning the whole row
    ("Insurance Agencies and Brokers") is neither name nor place. A table continued
    on the next printed page, without its header, is read by cell index — the next
    page's grid need not be the first page's (BHP) — unless the header's grid reads
    more places there (2026-10-08): Western Union's place sits behind a spacer cell
    on every page, and by index its pages two and three read none (44 of 102).
  - **Names under one-cell country rows** (BAT's Exhibit 8, ~400 subsidiaries):
    the country row is the place, inline stakes are read ("(51%)4", and of BAT's
    "(99.80%)(99.93%)" the first), up to the associates. Declared exhibits only.
  - **Deliberately not read** (removed again on 2026-10-07, the user's call: each
    served one to five filers, and the held-out check below showed what they do on
    filings they were not written for):
    - **one subsidiary per line, the place in words** — "Bluebottle Limited, a Hong
      Kong company", "…, incorporated in the Macau Special Administrative Region",
      "Sportradar AG, Switzerland", Ambev's "owns 99.83% of … interests in …
      (incorporated in Argentina)". Removed on 2026-10-08 (the user's call), though
      it served more filers than the others: 20 of the 287 lists read from the 600
      random 10-Ks (509 entries), 5 of 116 from the 2025 20-Fs, 6 of 201 of the
      first 302 2026 20-Fs (FinVolution, Melco, Ambev, Trip.com) — mostly smaller
      filers. It read combined 10-Ks' group lists as the filer's own (Duke Energy
      Ohio's 172, Texas-New Mexico Power, Idaho Power: siblings and the filer's own
      parent as its subsidiaries), and a parent stated in words ("a subsidiary of
      Idaho Power Company") not at all, so the rows came out flat. None of these
      filers had a list before the layout readers; the dev graph read none of them;
    - (names without a place in a DECLARED exhibit, and the place a lead sentence gives
      them, are read again since 2026-11-09 — findings item 82, see the statuses below)
    - names without a place, the place only in a heading ("Subsidiary (PRC):",
      Recon) or one sentence ("All … are incorporated in Chile", Banco de Chile) —
      a list like Karooooo's yields only the names that state their place;
    - a table naming no place column (Banco Santander Chile, Enel Chile);
    - the text layer behind scanned pages (Amer Sports, Borr, Polestar);
    - a list the filer declared as another exhibit (Yatra's "EX-10.8").
  - Also not read: page images without text (POET, Currenc, COSCIENS), a pointer to
    a note of the annual report (KT, POSCO, RELX), prose (Highway Holdings), an
    org-chart of arrows (K Wave), a table with no labelled name column (Grupo
    Aeroportuario del Sureste).
  - **Held-out check** (2026-10-07, filers the rules were not written against: the
    160 filers of a 2025 20-F with none in 2026, and 600 random 2026 10-K filers;
    every name of every gained or changed list checked against the document):
    - lists read: 2025 20-Fs 110 → 116, 10-Ks 261 → 287; none lost (111 and 267
      without the one-per-line reader, removed the next day);
    - the 32 lists gained: 739 entries, 722 right, 3 junk (the registrant listed in
      its own table, a branch), 14 with a wrong name, place or missing stake
      (LivePerson's "KATO ACQUISITION SUB | INC. — Delaware", cut at the comma);
    - the 13 lists changed: 213 entries better, 21 worse — Almacenes Éxito's
      stakes are now read but are the DIRECT parent's, and its "Direct controlling
      entity" column is not read (20); Lavoro loses one name that, its footnote
      mark stripped, equals another's (1). Fixed, see below — except Lavoro's;
    - what the removed readers produced there: 926 entries, 13 % fully right, 75 %
      without the place the document does give, 80 names with a description glued
      on ("Antuit, Inc. – a Delaware corporation"), 27 links to sister companies,
      Dow's parent Dow Inc. as its subsidiary; 6 of the 7 "tables without a place
      column" had one the header detection missed.
    - Open, not caused by this change: a combined 10-K's exhibit is its parent's
      list (Duke Energy Ohio files Duke Energy's 172, its own parent among them);
      parents named by a heading or by empty leading cells are not always read
      (Interactive Brokers, PureCycle — both fixed, see below and "The tree the
      filer draws"); a table continued after a page break is
      sometimes not read on (Western Union 44 of 102); the writer keys a list by
      name alone, so two subsidiaries of one name in two countries are one.
  - **The regressions it found, fixed** (compared on the same 1,062 filings: 10
    lists changed, none lost but Global-E's junk):
    - **A column naming each row's holder** — "Direct controlling entity",
      "Parent", "Owned by", "Controlled by" (the whole cell; checked before the
      ownership words) — parents the row (`parent_basis: "column"`, edge
      `structure_basis: "ex21_column"`); the filer named there puts the row
      directly under it. It beats a drawn indent. Almacenes Éxito, Atlas,
      Brightstar, KeyCorp. The parent is matched to the listed name it means —
      "Vía Artika S. A." is "Vía Artika S.A.", "… Services Ltd." the only listed
      "… Services Limited" — and the filer by EDGAR's name, accents and its
      "/NEW/" tag aside, but only with the same legal form: "PureCycle
      Technologies LLC" is a listed company, not the filer "… Technologies, Inc.".
    - **A parent the list does not carry**: the row stays under the filer, and
      now WITHOUT its stake — the stake is the named parent's, not the filer's.
    - **Empty cells before the name draw a tree** (PureCycle: the "Subsidiary"
      header spans four grid columns, each level one empty cell further in) — but
      not a column that holds row numbers in some rows. The filer's own line counts
      as the filer only at the root (TripAdvisor's nested "TripAdvisor LLC").
    - **A row naming the filer is the filer, not a subsidiary** (2026-10-30,
      findings item 17). NYT's list opens with "The New York Times Company —
      New York", the root of its tree; Occidental's carries "Occidental
      Petroleum Corporation — Delaware" among its 422 rows. The table reader
      keeps that row so the tree sees its root, and until then never dropped
      it; the runner only skipped it when the name lookup landed on the
      filer's node, which a leading "The" or EDGAR's "/DE/" defeated — the
      2026-10-29b rebuild wrote NYT as a copy of itself with nine subsidiaries
      under it. Now `parse_exhibit` drops it after the tree is drawn (its
      children hang directly off the filer), and the runner skips it as a
      safety net. `_is_filer` compares the row with every name the filer goes
      by ITSELF (`own_names`) — the node's (often GLEIF's or Wikidata's
      spelling), the register's other names, the dated former names of its
      own CIK or LEI (`former_names`, `gleif_former_names`), EDGAR's conformed
      name — with a leading "The", a "(dba …)" aside and the state tag
      dropped, but the legal form kept, spelled either way: "PBF Energy
      Limited" (British Columbia) stays a subsidiary of "PBF Energy Inc.",
      "The New York Times Company Pty Limited" one of NYT. The words may come
      in another order: EDGAR conforms a filer named after a person surname
      first, "PRICE T ROWE GROUP INC" for "T. Rowe Price Group, Inc."
      (`_unordered_key`). **Never the `aliases` bag** (2026-11-05, findings
      item 58): it merges Wikidata's aliases with EDGAR's former names, and a
      Wikidata alias can name another legal entity — the item for T. Rowe
      Price lists "T. Rowe Price Associates, Inc." (the adviser, its own CIK)
      as an alias of the Group, so the adviser's row read as the filer's own
      and both rebuilds wrote 34 of the list's 35 rows. The alias was only
      load-bearing because the comparison was word-order sensitive: an
      EDGAR-named node recognised its own row in natural spelling through
      Wikidata alone. A row with no legal form at all ("Chubb") is the filer when its
      letters are. And only where the filer is registered (`_at_home`): EDGAR's
      state of incorporation ("US-NY", "KY"; `incorporation_place` — the
      newest tagged cover first — 10-K/20-F/40-F/10-Q/8-K, `report_cover` —, EDGAR's header field else), else the
      node's own place — Perfect Corp. (Cayman) lists a "Perfect Corp." in
      Japan, the US and France, three subsidiaries. A row that names no
      place, or one we cannot map, cannot tell, so the name decides.
    - Letter footnotes "(a)"–"(h)" are no part of a name (Éxito, Crown Castle);
      a page footer "… Form 20-F 2025" is no company (BAT's country rows).
    - **What a row writes after the name is no part of it** (findings item 80,
      2026-11-11; `_lift_name_notes`). Over 208,442 rows of 4,384 cached
      exhibits: 952 bracketed "f/k/a" / "d/b/a" notes, 363 defined terms, 159
      bracketed stakes, 31 "owned by" notes, 10 tax ids, 5 note rows. A former
      name ("(F/K/A RCC Real Estate, Inc.)", "formerly known as …") goes to the
      node's `former_names`, undated; a trade name ("(d/b/a Ameren Illinois)",
      "a/k/a") to its `aliases` — both reach search. The filing's shorthand
      ("(“AGX”)") and a US tax id ("(87-41661458)") go. A stake note gives the
      row's stake where no column did ("(37.4% owned)", "(50% interest)"), and
      the holder it names becomes its parent as a parent column would
      ("(100% owned by Roadrunner Gas Transmission Holdings, LLC)"); "owned by
      Registrant" is the filer. A note naming two holders ("31.05% owned by …
      and 68.95% owned by …") names neither the parent nor the row's stake —
      the layout decides. A row that is only a note ("Wholly-Owned Subsidiary
      of Lucid Diagnostics Inc.", "(fka DE 201 Santa Monica, LLC)") is no
      company, and two spellings of one row are one row. **A place in brackets
      after the legal form is the row's jurisdiction** (findings item 112,
      2026-11-12; `_place_note`): Quaker Houghton (Pennsylvania) lists "Quaker
      Chemical Corporation (PA)" and "… (DE)" under "United States". Kept in
      the name, the Delaware company — GLEIF's 549300PJQ1R3WCWCPS54, which
      Wikidata's item for the filer states as the filer's own LEI — became a
      third node, and the Pennsylvania one, the filer, its own subsidiary. Only
      where the name before the bracket ends with a legal form and the place
      agrees with the column's country; the bracket becomes the jurisdiction
      when it is the finer one. "Alibaba Information Port (Wulanchabu) Co.,
      Ltd." (the bracket inside), "Foo GmbH (UK)" under Germany and "Acme
      Holdings (Delaware)" (no form before it) stay as filed. Over the 81
      filers dev had read (7,202 rows) 17 rows changed, all of them this shape
      (LVMH's "(Germany)", News Corp's "(UK entity)", Lennar's "(Florida)"),
      and the list key weighs the state, so Lennar's "Lennar Title, Inc." in
      Alabama and in California are two rows (+4).
    - **One name in two countries is two nodes** (the user's call, 2026-10-08):
      Lavoro's "Agrointegral Andina S.A.S." in Colombia and Ecuador. The list
      keeps one entry per name and place; the writer matches a name in its
      own country — the node of that name there, else one without a country,
      else a new node, never the namesake abroad. Since 2026-10-25 that holds
      for EVERY row that states a jurisdiction, not only a name the list
      repeats: the name key drops "Company", "Services" and the legal suffix,
      so Chubb's "Chubb Company Services Limited" (England), "Chubb Services
      Limited" (Cayman) and "Chubb Services Corporation" (Illinois) had become
      one node with three parents at 100 %, likewise "Rain and Hail Insurance
      Service, Inc." (Iowa) and ", Ltd." (Canada). A row without a jurisdiction
      still folds onto the namesake. **A state is weighed as a country is**
      (findings item 112, `graph_writer._by_subdivision`): a row that names a
      US state, Canadian province or UK nation takes the namesake registered
      there first, then one whose state is unknown, never one registered in
      another state — Quaker's Delaware row met the filer (Pennsylvania, no
      state on its node) first and was dropped as the filer's own row, while
      GLEIF's node of that name is US-DE. Over the 4,229 rows of the 81 read lists that name a state, resolved on dev with and without it, 9 change: Quaker's, and eight that had folded a company in one state onto another company in another — Berkshire's "XTRA LLC" (Maine) onto XTRA Corporation (Delaware), Tesla's "Tesla Insurance Company" (California) onto Tesla Insurance, Inc. (Delaware), Delek's "Delek Refining, Ltd." (Texas) onto the Inc. (Delaware), five "Lennar Title" companies onto the Maryland one. **A register-identified node is not a row
      that states another legal form** (findings item 87, 2026-11-09): the name
      key drops the form, so VIAVI's "Flex Co., Ltd." (China) met FLEX LTD. —
      the Singapore electronics group, an EDGAR filer whose node had no country
      yet — on the stem "flex", took it as the subsidiary and taught it "China";
      AMD's "Advanced Micro Devices GmbH" landed on AMD itself the same way
      (item 83). When the row states a form and every name the node bears
      states one, and none agrees (`sec_ex21.legal_name_key`), a node that
      carries a CIK, LEI or register id is not that row: the row gets its own
      node (`graph_writer._form_disagrees`). Only the node's names under the
      row's own stem count (findings item 83, 2026-11-11): Symbotic Inc. bore
      the SPAC name "SVF Investment Corp. 3", which ends in no form, and that
      alone kept its list's "Symbotic LLC" on the filer. Rows without a form ("Apple
      Operations Europe") still find the register node of their name, and a
      node without a hard id is matched on its stem as before, so two filers'
      spellings of one subsidiary still meet. Across the 1,062 filings ten
      lists do this. Some are two companies (Perfect Corp.'s Japanese, US and
      French "Perfect Corp.", which as one entry had resolved onto the filer
      itself and vanished); some read like one company's branch or foreign
      registration (Ziff Davis: Delaware and the Philippines; SFL: Bermuda and
      Canada), which now show as a second node — what the filer listed.
  - **Places, and a mapping bug**: "Mauritius", "Cyprus" and "Belarus" end in "us"
    and mapped to the **United States** — the US-suffix rule had no word boundary.
    Fixed; because `country` is written fill-only, a re-scrape does not correct
    nodes that already carry "US". "Hong Kong SAR, China" is Hong Kong (the comma
    rule took China), "… Special Administrative Region of the PRC", "Chinese
    mainland", "the Republic of Chile", "Kingdom of Saudi Arabia", "Congo,
    Democratic Republic of", Curacao, Holland. Trailing marks "(iv)", "^", "#" and a
    leading tree marker "~ " are not part of a name.
- All fallbacks run only when the table reader found nothing, so an exhibit read
  before is read exactly as before — except where the column grid now finds a cell
  the old index lookup missed (a stake in a split "100 | %" cell, a place).
- **`no_annual_filing`** instead of `no_exhibit` when the company files no 10-K or
  20-F at all (SoftBank, Vanguard, FMR: 13F/13G filers).
- **`no_subsidiaries`** when the declared exhibit SAYS there is nothing to list — ESS
  Tech's and Ethos' Exhibit 21.1 read "None." (findings item 82a, 2026-11-09): the
  filer's statement, not a list the reader missed; the gate closes on that filing as on
  a list, so the next run is `fresh`. A list that merely omits some subsidiaries
  ("certain subsidiaries … omitted", Ameriprise) is a list.
- **Read again since 2026-11-09 (findings item 82, the user's call), in a document the
  filing index declares EX-21 / EX-8.1 only:** **names alone, one per block** — Sirius
  XM's 18, Shenandoah's 17 — with the place a lead sentence gives them all ("… are
  organized in the Commonwealth of Virginia"), or by **a place heading over a group of
  names** (HCA's "ALABAMA" over 60 names, Movado's "Australia:"), none otherwise; the
  names must be most of the document's text blocks, and a block is a name only when
  every word is capitalised (or a small word a name may hold), it is not a heading, a
  caption ("Company", "Incorporation/Organization", "As of December 31, 2025"), an
  address, a date, the filer, or a name with its place set off after it
  (`_names_only_list`, `_looks_like_a_name`). A list whose names END with their place —
  DANA's "Ashwoods Innovations Limited United Kingdom", Kroger's "84.51 LLC [Ohio]" —
  gives every name its place when most of them carry one (`_glued_place`); the trade
  names under Kroger's "Also Doing Business As:" belong to the row above and are
  dropped; a row number ("1. Green Acquisition, Inc.") is not part of the name. And **a
  grid drawn without a `<table>`** — Ameriprise's "Subsidiary Name Incorp State" header
  block, then "Ameriprise Certificate Company DE" per block; BNY Mellon's "… – State of
  Incorporation: New York" behind its label (`_labelled_place_list`); a legal form is
  never read as the place ("… GmbH & Co. KG" is a German partnership, not Kyrgyzstan).
  The reasons the names-only reader was removed on 2026-10-08 are met since: the
  declared type (item 81) keeps a combined filing's sibling list from reading as the
  filer's own, and the own-row rule drops the filer's names. The population guard of
  2026-11-09 re-parsed the 4,384 cached exhibits: 88 that read zero rows now read a
  list (5,600 rows), 50 state "None", none that read a list before reads differently.
  Still not read: one subsidiary per line with its place in words ("Bluebottle Limited,
  a Hong Kong company"), a place set off after the name ("Sportradar AG, Switzerland"),
  Unilever's Companies Act s.409 list (item 82d).
- **No annual filing yet — the IPO's registration statement** (findings item 77,
  2026-11-08). The S-1 (F-1 for a foreign private issuer, Form 10 for a spin-off) carries the same Item
  601(b)(21) list as Exhibit 21(.1), and the first 10-K comes up to a year after
  the listing: SpaceX filed its S-1 on 2026-05-20, listed on 2026-06-12 and in
  November had filed only 10-Qs, so every rebuild logged `no_annual_filing` and the
  group showed no subsidiaries (its four significant ones: X Corp., X.AI LLC, CTC
  Property LLC, SpaceX Services Inc.). With no 10-K or 20-F at all,
  `list_from_registration` opens the newest S-1, S-1/A, F-1 or F-1/A filings
  — or, for a spin-off registered without an offering, Form 10 (10-12B / 10-12G)
  (`REGISTRATION_MAX_FILINGS` = 6 — an amendment usually re-files only what changed;
  SpaceX's two S-1/As carry no Exhibit 21.1) and takes the first candidate that
  parses. The declared type decides as everywhere: SpaceX's `exhibit21-sx1.htm` is
  Exhibit 2.1, the xAI merger agreement, and `exhibit211-sx1.htm` the list; an F-1's
  Exhibit 8 is counsel's tax opinion and never read. The edges are `EX-21`, dated as
  of the registration filing (`source_date`, no `since`), the run note says "list of
  the S-1 of …, no annual filing yet". The first annual filing replaces it: its
  exhibit URL opens the gate, and `mark_ex21_stale` dims what it no longer lists. A
  company that has filed a 10-K or 20-F is never read from a registration statement.
  Since 2026-11-09 `sec-ex21-history` walks the registration statement too, after the
  annual lists (findings item 79), so a later 10-K's "listed since" lower bound does
  reach back to the S-1 — see *Dating subsidiaries*. Measured 2026-11-08 through this code
  over every S-1/F-1 filer of 2024–2026 (2,659 CIKs from `form.idx`): 1,777 have an
  annual filing and are not touched; of the 882 without, **301 lists** are read
  (2,412 rows, 13 places unmapped; 44 lists of one row, SOLERA's 307 the longest),
  576 have none, 5 were lost to the network. A sample of 80 of the 576: 69 filed no
  subsidiary exhibit at all (SPACs, shells), 6 only other exhibits, 5 one the reader
  leaves for any form — one company per line with its place in words, "None.", a list
  of the filer alone. 51 of the 301 registrations were later withdrawn (`RW`); they
  are read all the same — the list was the company's as of the filing, and the
  edge's date says so.
- **One filing, several registrants** (2026-10-08). AEP files one 10-K for itself
  and seven subsidiaries, Duke Energy for eight, Eversource for four: one Exhibit
  21, the group's, reached from every co-registrant's CIK — read as AEP Texas's or
  NSTAR Electric's own list, it made their parent's other subsidiaries theirs.
  The filing's SGML header (`….hdr.sgml`, one request) names every registrant
  (`co_registrants`). A list that names the filer among its rows is not the
  filer's own (no company is its own subsidiary); when another registrant of the
  filing is absent from it, the list is that one's, and the filer keeps only the
  branch the list draws under its own row (`registrants_part`) — the list's
  indent, heading or parent column — or nothing. The run result says whose list
  it was (`group_of`); what an earlier read wrote from the group's list is
  dimmed (`stale`) like any subsidiary a newer list drops. Names match with the
  legal form spelled either way and a "(dba …)" aside, never across legal forms:
  a REIT and its operating partnership ("Hudson Pacific Properties, Inc." /
  "…, L.P.") file together. 40 of 1,829 annual filings measured are combined;
  of them, 7 lists change: NSTAR Electric 40 → 1, Northwest Natural Gas 60 → 5,
  Entergy Texas 66 → 0, Google LLC 2 → 0 (Alphabet's) — the parent's other
  subsidiaries gone — and the REIT operating partnerships: Vornado Realty L.P.
  388 → 0, whose list says it is "of both Vornado Realty Trust and Vornado
  Realty, L.P."; VICI Properties L.P. and Sotherly Hotels LP keep all but
  themselves only because "Subsidiaries of VICI Properties Inc." is taken for
  the listed "VICI Properties L.P." while headings match across legal forms —
  matched strictly, they read nothing too. The operating partnership holds
  most of its REIT's list, but the list does not draw it so: the known cost
  of the rule. Where every registrant is listed (Brixmor) or the filer is not
  (OneMain Finance in OneMain Holdings' list), the list is read as before.
  `sec-ex21-history` reads each older filing the same way. Not done for a list
  read from a 20-F's main document or an earlier filing.
- **One list per registrant — the heading says whose** (findings item 78,
  2026-11-08). A combined 10-K can carry a list for each registrant: Exelon
  eight (Exhibits 21.1–21.8, "SUBSIDIARIES - COMMONWEALTH EDISON COMPANY" …), a
  REIT and its operating partnership two ("Subsidiaries of VICI Properties Inc."
  / "… L.P."). Measured over all 6,360 10-Ks of 2026 (Q1–Q3): 43 carry several
  lists — 20 filings reached from their 43 registrants — and every one is a list
  per registrant; none splits one company's list over 21.1 and 21.2. The reader
  took the first that parsed, the parent's, so a partnership read nothing of
  its own (Kilroy L.P. 0 instead of 77, VICI L.P. 0 / 99, Host L.P. 0 / 322,
  Digital Realty L.P. 0 / 642), and SL Green's partnership, filing its own 10-K
  with both lists, read the REIT's. `own_list_first` now reads each candidate's
  heading (its SGML description and the text before its first row) and puts the
  list that names the filer — any of its names, or its name in the filing's
  header — first; it is the filer's own and is not re-read as another's
  (Brixmor's "BRIXMOR OPERATING PARTNERSHIP LP AND SUBSIDIARIES" lists the
  partnership itself). A list naming another registrant is that one's and
  dropped, unless the filer is a row of it — the group's list, whose branch
  under the filer is read as above. Names count whole, legal form included
  ("Kilroy Realty Corporation" is not "Kilroy Realty, L.P."), "&" as "and",
  dotted letters as one word; a name without a legal form never counts. All four
  readers (latest list, registration statement, earlier filing, history) do it.
  Guard, old vs new over the 69 dev filers with a list and the 43: 10 change —
  seven partnerships gain their own list, SL Green's OP reads its own, Brixmor's
  OP its own 499 (not the REIT's 504), Blackstone's fund no longer takes its
  (TE) twin's. The Vornado case above (one list "of both") is unchanged.
- **Not read: Unilever.** Its 8.1 is the full UK Companies Act s.409 list,
  subsidiaries mixed with associates and joint ventures in multi-column flowing
  text, over a thousand entries; it points to the significant subsidiaries in its
  annual report instead.

Honesty rules, learned from the real filings:

- **Significant subsidiaries only** — Reg S-K Item 601(b)(21) lets filers omit
  the rest (Apple lists 19, Alphabet 3). Absence proves nothing; nothing is
  inferred from it.
- **No stake is stated, none is invented** — most edges carry no `stake_percent`.
  Where a filer does state one it is read, wherever it is put (checked on a
  62-filer sample, 2026-09-26): an ownership column with or without the `%`
  sign (Astronics, Lincoln National), inline in the name ("The New York Times
  Building LLC (58%)"), and a cell naming **co-holders** — Chubb's "66.66%
  33.33% (Chubb Bermuda Insurance Ltd.)" draws the listed holding at 66.66% and
  a second OWNS edge from the co-holder at 33.33%, when the co-holder is itself
  on the list or is the filer ("12.01% (Chubb Limited)" becomes the filer's own
  stake). A co-holder's name is resolved only among the listed subsidiaries,
  never in the wider graph, and a co-holder's edge is typed by its share (the
  0.0000003% nominal second shareholder Mexican law requires is `minority`,
  not `controlling` like a listed subsidiary). The run result counts
  `co_owner_edges`. Only a **bare** first share is the listed parent's: when
  the first share names its own holder ("46.3425521% (Vigilant Insurance
  Company) … 17.0140717% (Chubb INA International Holdings Ltd.)"), the parent
  gets the share the cell names for IT — under a nested parent as under the
  filer — or none. Chubb Seguros Colombia had summed to 129 % (the parent got
  Vigilant's 46.34 % and lost its own 17.01 %) and Chile to 199 % (the parent
  got its Chilean branch's 98.97 % beside the branch) (findings item 100). A
  co-holder named like the row's own tree parent but for "Holding"/"Holdings"
  is that parent (Chubb's Indonesian row).
- **One list, many printed pages.** Chubb's exhibit is eleven tables with a
  header row on the first only; the ownership column was lost on the other ten.
  A header-less table now inherits the previous table's columns when its rows
  fit them, and is then held to the same content check as any header-less
  table (its jurisdictions must map to countries), so a securities table after
  the list does not inherit. A header naming only the jurisdiction column
  (Eversource: "State of Incorporation"; Lincoln: a blank first cell) infers
  the name column from the rows — 6 of Eversource's 40 subsidiaries used to
  survive. Bare two-letter state codes ("CT", "DE") are US states, not
  countries. Footnote marks glued to names ("USPI Holding Company, Inc.1",
  "NSTAR Electric Company (2) (3)") are stripped.
- **The tree the filer draws, and only then (2026-09-27).** About 1 in 8
  filers shows the group structure: an **indentation tree** (Chubb, seven
  levels; Eversource; NYT; LanzaTech; JPMorgan in part — drawn with CSS
  padding or runs of `&nbsp;`) or a **"Subsidiaries of X" heading** between
  tables or as a header cell (Tenet: 813 of 1,162 under "Consolidated
  Subsidiaries of USPI Holding Company, Inc."; Inter & Co: "Subsidiary of
  Banco Inter S.A."; with a lead-in since 2026-10-08 — Interactive Brokers heads
  each table after the first "The following is a list of subsidiaries of IB
  Exchange Corp:", also "Below is a list of", "List of", "… subsidiaries and
  branches of"; a sentence that merely mentions subsidiaries is no heading).
  A row is never its own parent, but a namesake with another legal form is
  another company ("Covestor Limited" under Covestor, Inc.; the same in a
  parent column). **A heading parents rows only when the list carries the
  company it names** (2026-10-08): across 1,889 filers, 1,166 of 1,196 heading
  parents named the filer under another name ("THE PROGRESSIVE CORPORATION",
  Altaba's "Yahoo! Inc.", "HAFNIA LIMITED – EXHIBIT 8.", "AFG", "the VIEs") —
  the writer found no such node and dropped the row's stake (190 stakes,
  Hafnia's 91). Those rows are the filer's now. The named company is matched
  as the list writes it, the same legal form spelled another way ("Ltd" /
  "Limited", "PLC" / "Public Limited Company"); not another legal form ("ADS-TEC
  ENERGY PLC" is not the listed "ads-tec Energy Inc.") nor none ("Subsidiaries
  of WISeKey" is not the listed "WISeKey SA"). A parent column is matched
  more loosely — it names group companies, not the filer: Atlas's "Seaspan
  Holdco III" is the one listed "Seaspan Holdco III Ltd.". Each subsidiary is
  then drawn **under that parent**
  (`direct_or_indirect: direct`, `structure_basis: ex21_indent` /
  `ex21_heading`, stake from its row) and **not under the filer**: a
  filer→subsidiary edge an earlier flat read drew is withdrawn
  (`sec_writer.detach_owns_sec` — SEC's claim goes; the edge goes only if it
  was SEC's alone, otherwise it is re-answered from the other source's claim).
  This was a deliberate choice over keeping the filer's line as an "indirect"
  holding: the panel's "Held indirectly" group was a compromise. Counted as
  `nested` and `detached` in the run result; `sec-ex21-history` walks the tree
  and dates each (holder, subsidiary) pair.
  - Only an unambiguous tree counts: at least two indentation levels, at
    least three indented rows, not every row indented, every indented row
    with a less-indented row above it, a stray indent far beyond its
    neighbours treated as noise. The look-alikes stay flat: BlackRock's
    uniform hanging indent (one level), Clearway's "SUBSIDIARIES OF CLEARWAY
    ENERGY, INC." repeated on every page (it names the filer), Chevron's
    "…CORPORATION1" (a footnote), "Subsidiaries of the Registrants". A parent
    the list does not itself carry (Altaba's "Subsidiaries of Yahoo! Inc.") is
    ignored and counted as `unresolved_parents` — a name is never resolved in
    the wider graph.
  - A marker GLEIF **stated** (no `structure_basis`) is never overwritten by
    one inferred from layout; the GLEIF delta recognises its own edges by the
    absence of a basis.
  - Flat lists (DaVita, Tesla, Occidental, News Corp, NOV — most filers) say
    nothing about depth and get no marker; only GLEIF/PSC supply their depth.
- **Every row is graded by how it was read** (`read_from`, data-model.md *How
  surely it was read*): `table` for a cell under a header the filer wrote for
  that table; `layout` for a carried header (the next page's rows), the
  headerless first-two-cells heuristic, a list grouped under country headings
  and the country-rows reader; `prose` for the paragraph reader (lines shaped
  like "Name (Jurisdiction)" — never `narrative`, which is a fact in a
  sentence). The edge is as
  surely read as its least sure part (`edge_schema.weakest_reading`): a row from
  a table placed under its parent by indentation or a heading is a `layout`
  edge, one placed by a "Direct controlling entity" column stays `table`, a
  co-owner's edge takes its row's grade. The run stamps the grade on the claim
  and the edge; `manage.py quality-report` counts edges per source and grade,
  which is where the next parser improvement should go.
- **Jurisdiction text is kept as filed** ("Delaware, U.S." stays); the ISO-2
  country is a separate mapped view ("Delaware, U.S."/bare state names → US,
  country names through the shared `nationality_to_iso2` table). Unmappable
  jurisdictions store the text with no code and are counted in the run result
  (`unmapped_jurisdictions`), never guessed.
- **The finer grain is preserved, not collapsed to the country.** "Florida,
  USA" becomes both `country: US` AND `jurisdiction_code: US-FL`, so the panel
  shows "Registered in: Florida" rather than only "United States"
  (`jurisdiction_subdivision`, ISO 3166-2, for the families the UI can name:
  US states, CA provinces, GB nations, and the AE/KN emirates/islands GLEIF
  uses). Sparse by nature — a plain country has no subdivision.
- **Subsidiaries come without hard ids** — resolved by name first (an existing
  GLEIF/PSC node wins and gets the edge), created with their registered country
  otherwise. Legal names + jurisdiction are far better dedup keys than
  community labels; the scoped auto-dedup runs on the same scrape scope. A row
  finds its node by the node's `name` and `name_normalized`, then — through the
  full-text index — by a register's **other current name with the legal form
  kept** (GLEIF's transliteration "APPLE KOREA LIMITED" of 애플코리아 유한회사,
  "Tencent Holdings Limited" of 騰訊控股有限公司) or by the node's own name **in
  another word order**, three or more words besides the form (EDGAR's "PRICE T
  ROWE ASSOCIATES INC" for the row "T. Rowe Price Associates, Inc.";
  `graph_writer._namesakes_by_other_name`, findings item 62). Never by a node's
  `aliases`: a knowledge base's labels and other filers' spellings name brands
  and relatives — "MESA AIRLINES INC" sits on Republic Airways Holdings' node,
  and the Associates' name on the Group's as on the adviser's. A namesake
  registered in another country stays a company of its own ("New York Times
  Limited", GB, is not NEW YORK TIMES CO). Until 2026-11-06 only the two name
  fields were read, and eight such rows on dev were uuid twins of the
  register's node.
- **One annual filing = one ingest** — the freshness gate keys on the exhibit
  URL (it embeds the accession), stamped only on a completed run; a newer
  filing opens the gate by itself, `--force` re-reads now.

Verified against real filers before the parser was written: Apple (19 rows,
two-column table), Microsoft (8, "United States" spelled out), Alphabet (3,
bare "Delaware"). The parser reads `<tr>/<td>` rows, drops header/registrant/
prose rows, strips the significance asterisk, and de-duplicates by casefolded
name.

The DEF 14A beneficial-ownership table's 5 % holders are read since findings
item 86 — see "The table's 5 % holders" above.

---

### Dating subsidiaries — "owned since at least" (`sec-ex21-history`)

One exhibit dates nothing: it lists what is held at year-end. The company's
**older** annual filings do: `manage.py sec-ex21-history <company> [--max-filings N]`
(`run_sec_ex21_history`) reads its 10-K/20-F exhibits newest first — the inline
submissions list plus up to three older pages, 25 filings by default, about two
EDGAR requests each — and gives every current Exhibit 21/8.1 subsidiary the
**fiscal year-end of the oldest list in its unbroken run of listings**, counting
back from the newest.

- **A lower bound, and marked as one:** `since` = that list's fiscal year-end
  (EDGAR's report date; the filing date only where none is given),
  `since_basis = "first_listed"`, `since_source_url` = the filing. The timeline
  says "since 2014 or earlier". The year-end, not the filing date: a list is as of
  the year-end, and a December-year company files in the next calendar year — its
  FY2025 list, filed in February 2026, proves the holding at 2025-12-31.
- **The run stops at the first gap** — a year the name is missing, or an exhibit
  that cannot be read (early plain-text ones). Filers may omit insignificant
  subsidiaries, so a gap proves nothing; stopping there keeps the bound true.
- **The walk reaches the registration statement** (findings item 79, 2026-11-09): after
  the annual lists, the S-1 / F-1 / Form 10 filed BEFORE the oldest annual filing read —
  newest first, at most `REGISTRATION_MAX_FILINGS` — each `as_of` its filing date (the
  list describes the group as registered). Tesla's S-1 of 2010-06 is older than its
  first 10-K's year-end; on dev 24 of the 59 Exhibit 21 filers registered after 2001
  with such a list (Domino's 2004, the 2021 IPOs, News Corp's Form 10 of 2013), so
  their subsidiaries' lower bounds reach up to a year further back. A registration
  statement filed after an annual report (a follow-on offering) is not walked; a
  1990s plain-text S-1 is a gap, like an unreadable 10-K.
- **"First listed 2025" where the history can say so:** when the list for the
  year before was read, does not name the company, and no older list does
  either, `since_basis = "newly_listed"` instead. The readers show it as "first
  listed 2025" and time travel hides it before that year. Not when an even
  OLDER list names it (dropped and back — on News Corp's 14 lists that is 37 of
  the 181 subsidiaries missing from the year before), nor when the list before
  is unreadable or there is none: those stay `first_listed`, "or earlier". A
  re-run rewrites the basis on the same date when it now knows more.
- **On the pair's one edge**, whichever source holds its answer: a subsidiary
  the UK register also records keeps the register's stake and gains the bound.
  The subsidiaries come from SEC's Exhibit 21/8.1 **claims**, not the edge's
  filing type, and a pair no list ever named is never dated.
- **Only earlier, never later:** a `since` that is already earlier (a stated start,
  a previous run) is kept. A subsidiary listed only in the newest filing gets that
  year-end — "since 2026 or earlier" is true too (newly acquired, or newly
  significant enough to list). The claim for the pair moves with the edge.
- Names are compared normalised ("Dow Jones & Company, Inc." = "DOW JONES &
  COMPANY INC"); a subsidiary the graph knows under another spelling (a GLEIF
  name) is counted as `unmatched` and stays undated.
- Manual command for now (new pipelines start manual); run `sec-ex21` first.

## Business combinations — the acquirer's XBRL facts (`sec_acquisitions.py`)

Every material acquisition since 2009 is tagged in the acquirer's own 10-K /
10-Q financial statements as **fields**: an axis member for the acquired
company (`us-gaap:BusinessAcquisitionAxis` = `goog:WizIncMember`), the
consideration paid (`us-gaap:BusinessCombinationConsiderationTransferred1`)
and the closing date. That is the one SEC family that gives a **stated start**
for an ownership edge — Exhibit 21 lists what is held at year-end, a 13D/G
dates a threshold crossing — and it names companies the filer's Exhibit 21
omits as insignificant: Alphabet's FY2025 list has three subsidiaries; Wiz
(closed 2026-03-11, 29.5 bn) and Intersect (2026-03-10, 5.9 bn) are here.

`manage.py sec-acquisitions <company> [--force] [--max-filings N]`
(`run_sec_acquisitions`, `POST /scraper/sec-acquisitions/run`): submissions
API → the newest 10-K / 10-Q (8 by default, ~2 years) → each filing's
`index.json` → the XBRL instance (`*_htm.xml`) and, for a filing that states a
deal, its label linkbase (`*_lab.xml`) → acquirer → acquired company, written
with `since` = the closing date (`since_basis` null: stated), `event_date`,
`value_usd` = the consideration, `ownership_type` controlling with **no
stake** (a business combination means control; no percentage is tagged),
`filing_type` `10-K XBRL` / `10-Q XBRL`, `read_from` `field`, `source_url` =
the instance document. All three documents are immutable filing files, so the
cache serves every later run. The company must already carry a CIK (409 /
`needs_sec_scrape` otherwise, like Exhibit 21).

What the instance does and does not say — learned on Alphabet's three filings
(FY2025 10-K, Q1 and Q2 2026 10-Qs), the rules the reader follows:

- **The closing date lives only in the context period**, never in a fact:
  the consideration fact's context is `instant` 2026-03-11, or
  `startDate = endDate`. A consideration fact in a longer period is still a
  closing, written **undated** and counted `undated`.
- **Announced and closed are different concepts.** The FY2025 10-K tags Wiz
  with `PaymentsToAcquireBusinessesGross` (the agreed 32 bn) in a March-2025
  month and Intersect with `BusinessCombinationPriceOfAcquisitionExpected`.
  Only a consideration-**transferred** fact is a closing; a member on the axis
  without one is a pending deal, counted `pending_only` and never written.
  (A pending-deal node is the parked "view into the future" idea.)
- **Single-axis contexts only.** The intangible-asset classes under a deal
  (`FiniteLivedIntangibleAssetsByMajorClassAxis` beside the acquisition axis)
  are a breakdown of the deal, not the deal; counted `multi_axis_contexts`.
- **The target carries no identifier** — no CIK, no LEI, no percentage. Its
  name is the member's standard label ("Wiz Inc [Member]"; "[Member]" and a
  trailing *Acquisition / Merger / Transaction* dropped: "Intersect
  Acquisition" is Intersect), read from the filing's **`MetaLinks.json`**
  first — EDGAR's renderer writes it beside every inline-XBRL filing,
  whichever agent filed it — then from the label linkbase (`*_lab.xml`, which
  Workiva filings ship and Donnelley ones keep inside the zip), and only then
  from the de-camel-cased QName. Entities in labels are unescaped ("H&amp;E"
  → "H&E"). Across the 144 dev filers every deal was named from a label.
- **A member is not always one company.** Skipped and counted
  (`skipped_aggregate`): a label standing for several deals ("Other
  Acquisitions", "Current Year Acquisitions", "Series of Individually
  Immaterial Business Combinations"); two companies in one member — two legal
  forms joined by *and*, a comma-joined list, or more than eight words
  (Builders FirstSource's "Alpine Lumber, O.C. Cluss, Truckee Tahoe, …");
  and assets or a business line bought without a company — a name with no
  legal form made of the words such purchases are described in ("Industrial
  Technologies", "Fiber-To-The-Home", "Gulf Coast NGL Pipelines", "Acquired
  Property"). "Jackson Labs Technologies, LLC" keeps its LLC and stays.
  The company is then resolved **by name** like an Exhibit 21 row — an
  existing GLEIF / PSC node wins ("Wiz Inc" lands on `WIZ, INC.`), else it is
  created without a country. A filer that names itself (Republic Airways after
  its reverse merger with Mesa) is refused as a self-owning edge.
- **Member QNames are not stable across filings** (`goog:IntersectMember` in
  the 10-K, `goog:IntersectAcquisitionMember` in the next 10-Q): the reader
  dedupes by normalised name, newest filing first (`repeated` counts the rest).
- **Contexts of another CIK** (a co-registrant filing's other subjects) are
  not this filer's deals. **Dimensional facts never reach the aggregated XBRL
  APIs** (companyfacts, frames): the instance is the only place to read them.
- **Only material deals are tagged**; absence proves nothing. XBRL financial
  statements begin in 2009, so an older acquisition (Google–YouTube, 2006) is
  reachable only through prose (an 8-K Item 2.01) or the older Exhibit 21s.
- **A deal states a beginning, never an end.** A later divestiture is tagged
  under other concepts (`DisposalGroup…`, discontinued operations) that this
  reader does not read, so an acquisition edge gets no `until` from here; a
  register (GLEIF, PSC) or the Exhibit 21's staleness marking ends it. The
  consideration is the price paid, not the company's value; a zero or
  negative figure is a tagging slip and is dropped, the deal kept.

Two SEC families can speak about one pair, and neither overrules the other
(`sec_writer.write_acquisition_sec`):

- **The pair already has an SEC edge of another filing type** (an Exhibit 21
  row, a 13D): the list keeps the edge's *answer* — type, stake, grade, link —
  and gains what only the deal states: the closing date (combined with the
  start the edge has: earliest wins, a stated day beats a bound on the same
  day), the price, the event date. The deal is recorded as its **own claim**:
  an owns claim whose `filing_type` is an acquisition type is keyed apart from
  the source's other owns claim for the pair (`claims.ACQUISITION_FILING_TYPES`),
  so the Sources panel shows "SEC EDGAR · EX-21" and "SEC EDGAR · 10-Q XBRL"
  side by side and the Exhibit 21 queries (history, staleness) never see it.
  Result counts it as `enriched`, not `total`.
- **Otherwise** the ordinary SEC write: a new edge, or the takeover of a pair
  another source drew. A later Exhibit 21 read of the same pair leaves the
  closing date (`combine_since` keeps the earliest start and the list brings
  none) and the price in place while the type and grade become the list's.
  Same end state whichever order the two run in.
- **The filer is the group.** Its XBRL does not say which group company
  bought, so the edge hangs off the filer with no `direct_or_indirect` marker.
  When the graph already carries a chain from the filer to the company
  (GLEIF: Alphabet → Google LLC → Wiz), the group-level edge is flagged a
  `shortcut` (`maintenance.mark_shortcut_for_pair`: reachable over current,
  drawn, non-indirect edges within six hops) and the tree does not repeat the
  company at two levels. A chain imported *later* is noticed on the next run.

Freshness gates on the newest instance read (`sec_acquisitions_ingested`): a
newer 10-K / 10-Q opens the gate by itself; `--force` re-reads from the cache.
Manual command for now (new pipelines start manual); run the SEC EDGAR scrape
first.

**Measured on the whole dev population before merging** (2026-10-12, every
SEC filer the dev graph held, newest three 10-K / 10-Q each, read-only): 144
filers, 65 of them with an XBRL 10-K / 10-Q (the rest are fund managers and
13D/G co-filers), 193 instances read, none unparseable; 23 filers state a deal,
60 deal rows, every one named from a label; 14 members skipped as baskets,
aggregates or asset purchases; 166 pending-only rows (announced deals, old
goodwill members). Three real deals come undated because the filer tagged the
consideration over the reporting period — Chevron → Hess (48 bn), JPMorgan →
First Republic Bank (67.9 bn), SmartStop → Argus — and are written without a
start. Request budget: one submissions call plus two to three cacheable
documents per filing.

## Form F-6 — a foreign issuer's ADS CUSIP (`sec_f6.py`)

A foreign company whose shares trade in the US as American Depositary Shares
files no 13D/G cover about itself and often no 10-K, so no SEC read gave its
node a CUSIP — and the securities bridge (docs/deduplication.md, "The
securities bridge") reads nothing else. Its ADR depositary registers the
programme on **Form F-6** (and F-6EF, F-6 POS, F-6/A), filed under the
**foreign issuer's CIK**, and the form of receipt in the deposit agreement
states the ADS CUSIP: Nestlé's F-6 POS of 2026-02-20 "ADS CUSIP No.:
641069406", its F-6EF of 2009 "CUSIP NO: 641069406", its F-6/A of 2004 the old
Rule 144A ADS "641069 50 5". GLEIF's LEI-ISIN file maps US6410694060 and
US6410695059 to Nestlé's LEI.

What the issuer's own SEC scrape does (findings item 72, 2026-11-07):

- the F-6 family filings from the submissions document, newest first, at most
  eight; a filer without one costs nothing more;
- per filing the **full submission text** (`<accession>.txt`, one request: the
  CUSIP sits in an exhibit, a different one per filing, never in the primary
  document);
- after the word "CUSIP" and its label ("No.", "NO", "Number(s)", "#"), a
  nine-character code — grouped 6-2-1, bracketed, broken over a line — taken
  only when its **check digit** holds. The receipt is a template in most
  filings: "CUSIP NUMBER: _______" is a blank to fill in, "a CUSIP number that
  is different from any CUSIP number…" is prose; neither yields a code;
- it stops at the first filing that states one (the programme in force); a
  request lost to the network stops the reading and marks the run `partial`
  (section "F-6 ADS CUSIP"), so an older filing never stands in for a newer;
- the runner adds the code(s) to the node's `cusips` and fills `cusip` when
  empty (`runner_sec._keep_ads_cusips`) — beside a 13F table's or a 13D/G cover's
  code, never instead;
- the same texts state what one ADS represents; the newest filing read that
  says is handed to the share count (`ratio`, `ratio_date`; see *A holding in
  depositary shares* above). No filing is read for the ratio's sake.

Measured on dev's 142 scraped filers with a CIK: three state one — NESTLE SA
(641069406; the bridge joins it with GLEIF's Nestle S.A.), Alibaba (01609W102,
confirming the LEI it holds), Unilever PLC (904767704, an ADS GLEIF does not
map). Wesfarmers' six F-6 filings leave the CUSIP blank (an unsponsored
programme): nothing is written, never a guess. The 13F reader gains too: it
searches info tables by every code in `cusips`, and 13F managers report an
ADR by its ADS CUSIP.

## Form D — private-company boards (`sec_formd.py`)

Every Reg D raise is notified on Form D, filed by the ISSUER as structured
XML — the only statutory family that names a private company's board.
SpaceX's (pre-registration) Form D lists Musk, Shotwell, Gracias, Jurvetson:
people no 13F or 13D/G could surface for an unregistered issuer, and where VC
partners' board seats become visible.

`manage.py sec-formd <company>` (`run_sec_formd`): submissions API → newest
D/D-A → `primary_doc.xml` → related persons → HAS_ROLE edges (Form D's own
vocabulary: Executive Officer / Director / Promoter), `source_date` = the
filing date — Form D states NO tenure dates, so the filing's age is the
honesty marker. The issuer's stated jurisdiction fills `country` +
`jurisdiction_code` if missing.

Learned from the probe band (10 filings across the size spectrum):
- fund filings list their **GP LLCs as related persons** with a literal
  `N/A` first name — the filler is stripped, and corporate names are skipped
  entirely (the Berkshire rule: a company is never minted as a Person) and
  counted in `corporate_skipped`;
- offering amounts are parsed but deliberately NOT written to the graph —
  a raise is an event, not ownership; a future timeline concept may want it.

One filing = one ingest, keyed on the accession; `--force` re-reads. Older
Form Ds hold earlier boards — history for a later iteration.

---

## The filing cache — EDGAR's golden copy (`sec_cache.py`)

A filing is immutable once filed: an accession number never changes content,
and an amendment is a NEW accession. So
`https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{file}` is a perfect
cache key — and every rebuild, `--force` and 13F second pass used to
re-download exactly those bytes.

`_response` (the single funnel every SEC fetch goes through) serves an
Archives file from the cache when present and writes it after a successful
fetch. Two layers, both optional and independent, same `cik/accession/file.gz`
layout in each:

| layer | setting | where | for |
|---|---|---|---|
| local | `SEC_CACHE_DIR` | this machine's disk, gzipped, atomic rename | the fast layer (~1 ms a file) for rebuilds that read thousands of filings |
| shared | `OBJECT_STORE_*` (prefix `edgar/`) | the project's S3-compatible bucket (`app/objectstore.py`) | one copy visible from every environment — Render has no disk and uses only this; a machine with both backfills local from a shared hit |

Read order local → shared → sec.gov; a fresh fetch writes every layer that is
on. Measured on a Form D: 10.6 s from sec.gov, 0.15 s from the bucket, 1 ms
from local disk. Both are best-effort — a full disk or a bucket outage logs a
warning and the scrape fetches from the source; an undecodable object is a
miss and gets overwritten. A read timeout is an outage too: until 2026-11-26
`objectstore._is_missing` read the store's error code off any exception with a
`response` attribute, and botocore's `ReadTimeoutError` has one set to `None` —
so a slow bucket raised inside the handler meant to absorb it, and a rebuild
died in its import's geocoding (the geocode cache is in the same bucket).

**Only Archives files are cached — never searches or listings.**
`sec_cache.cacheable()` is the one place that decides, and it is deliberately
narrow: `data.sec.gov/submissions` grows as filings arrive, EFTS results
change, and the daily/full indexes are appended to. Caching any of those is
how a scraper silently stops seeing new filings — the "SpaceX registered in
2026 and we never noticed" failure. A URL with query parameters is never
cached (parameters are what make a request a search).

Sharing one bucket across dev and prod is safe for exactly this content:
public, immutable, environment-independent, and never authoritative — losing
an object costs one re-fetch. Keyed by filing, not by company (a 13F
information table is stored once however many companies it mentions), and
only CIK-bearing companies fetch anything, so expect single-digit GB per year
gzipped for the whole US reporting universe. `manage.py sec-cache stats`
reports both layers.

Data protection: the cache is another place filings that name people rest
(Form 4 insiders, Form D related persons). Recorded in `pamten-legal`'s
Art. 30 register and processors list; suppression lives in the graph writers,
so a suppressed record is not resurrected by a re-import from cache.
