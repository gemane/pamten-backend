# SEC EDGAR Scraper — Research & Implementation Notes

---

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
| `sec_client.py` | The HTTP client, the retry, requests lost to the network, the filer record (`_submissions`) with its per-scrape and per-pass memo, the full-text index and which of its hits are about an issuer, CIK and URL helpers |
| `sec_lookup.py` | A name → its filer: the tickers file, EDGAR's name index, the bulk name list, a person's CIKs |
| `sec_filer.py` | What a filer's own record says: country, headquarters, website, SIC, former names, LEI, the annual report's cover |
| `sec_13dg.py` | An issuer's 13D/G statements (`fetch_ownership_filings`) |
| `sec_13dg_text.py` | Reading a statement's cover page and text; the stake arithmetic |
| `sec_13dg_xml.py` | Reading a structured statement (the XML filed since December 2024) |
| `sec_holdings.py` | A filer's own 13D/G statements (`fetch_filer_holdings`) |
| `sec_insiders.py` | Form 3/4/5 insiders, the 8-Ks with departures, an insider's holding |
| `who_leaves.py` | Whom an 8-K's Item 5.02 says is leaving, when, and which seats |
| `departure_reader.py` | The same item as a language model read it, checked against the text, and the two readings made one |
| `sec_shares.py` | Shares outstanding, the denominator of a stake |
| `sec_13f.py` | Quarterly 13F holders, a manager's affiliated filers |

These modules call each other's functions through the module
(`sec_client._get_text(...)`, not `from sec_client import _get_text`), so a
test that patches a function in its home module reaches every caller. The
other SEC readers (`sec_ex21.py`, `sec_roster.py`, `sec_formd.py`, `sec_f6.py`, `sec_ads.py`,
`sec_class_end.py`, `sec_acquisitions.py`, `sec_names.py`, `proxy_statement.py`)
and the writer (`sec_writer.py`) were separate files before.

These write what was read. Each imports only modules that stand below it here:

| Module | What it writes |
|---|---|
| `runner_sec.py`, `runner_sec_filings.py` | One company's scrape and its seat holders; the SEC pipelines with a command of their own |
| `group_history.py` | A 13D group's older statements and its former members |
| `table_pass.py` | The issuer's own ownership table against the graph: the statements filed since, the holders it adds, those it no longer names, its votes |
| `ownership_filings.py` | An issuer's 13D/G statements: the holder nodes, voting groups and joint filings, the holdings open or ended |
| `sec_writer.py` | The single edge with its claim (a stake, a seat, a membership) and what ends it |

What several of them need stands below them, in small modules that import no reader and
no writer (findings item 402; `tests/test_base_modules.py` holds them there):

| Module | What it answers |
|---|---|
| `mapper.py` | What a name is: a person, a company, its keys with and without the legal form |
| `cusip.py` | Whether nine characters are a CUSIP: the check digit |
| `group_members.py` | The parties of a joint 13D/G as keys, and when two are one party |
| `countries.py` | The ISO code of a country or a nationality, however it is written |
| `officer_title.py` | Which offices of the company an officer's title names |
| `app/share_class.py` | Which share class a title names |

---

## The readers, one file each

This page is the overview: the modules, the endpoints, the request budget and the cache.
Each reader's research and rules are in their own file under [`sec-edgar/`](sec-edgar/):

| File | What it covers | Words |
|---|---|---|
| [Finding the company: CIK and former names](sec-edgar/cik.md) | The filer number a name resolves to, and the names a filer had before | 5,075 |
| [Large shareholders — Schedule 13D / 13G](sec-edgar/13dg.md) | Holders above 5 %, their statements, groups, exits and endings | 40,120 |
| [Quarterly holdings — Form 13F](sec-edgar/13f.md) | Institutional managers' quarterly positions | 4,914 |
| [Executives — Form 3 / Form 4](sec-edgar/insiders.md) | Officers, directors and their holdings of record | 10,190 |
| [The proxy statement — DEF 14A](sec-edgar/proxy.md) | Voting power, the ownership table's holders, its footnotes, and the table read a second time by a model | 14,536 |
| [Subsidiaries — Exhibit 21](sec-edgar/ex21.md) | The statutory subsidiary list of a 10-K or 20-F | 8,782 |
| [Business combinations — XBRL facts](sec-edgar/acquisitions.md) | What an acquirer's financial statements say it bought | 1,292 |
| [Industry code, Form F-6 and Form D](sec-edgar/other-forms.md) | The filer's SIC code, a foreign issuer's ADS CUSIP, private-company boards | 1,097 |

---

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
gets (`Retry-After` honoured, capped at 30 s). The full-text index is asked again after
any 5xx (`_asked_again`, findings item 331): its 500 is the search cluster's bad
moment — fifteen 13F searches got one within three minutes of the rebuild of
2026-12-22, and each of those pages answered the next morning. And up to **three**
times, after 2, 5 and 10 s (`_waits`, item 344): in the 13F phase of the rebuild of
2026-12-22b 33 of about 160 searches got a 5xx and seven of the 33 another on the retry,
one in five either way, so Berkshire's eighty searches were `partial` twice in one
night. Everything else has one retry in all: a stall followed by a 503 raises. A connect error is not retried. Each retry logs a warning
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
Nor does one open what a rule had ended: a Form 25 or 15 that did not arrive
makes the run `partial` too (section "class ends"), and the holdings it had
ended stay ended (findings item 478).

**A single lost request is told and counted.** Per-filing failures (one index
page, one Form 4, one 13D/G document) still drop just that filing, so the
scrape goes on; about twenty callers swallow the error. Until 2026-11-03 the
only trace was the "retrying once" line written *before* the retry: the
2026-11-02 rebuild logged 85 of them and could not say which lost a filing (a
Form 4 stalled during Morgan Stanley's scrape, whose count was 70 against 75
before; findings item 45). Now `_response` itself tells every request that
ends in an error other than a 404 — a retry that failed too, a 429/503 that
came back twice, and the errors it does not retry (a refused connection, a
500 from anywhere but the full-text index, a 403):

    SEC EDGAR: request lost (ReadTimeout, after the retry) on <url>

The 429/503 retry logs a line of its own (`HTTP 503 on <url>, retrying once
after N s`; the index's 5xx `retrying (2 of 3) after 5 s`). `run_scrape_sec_edgar` wraps the scrape and its writer's lookups
(an insider's own Form 4) in `collect_lost_requests()` and returns the count
as `lost_requests`; the run stays `ok` (or `partial`, for a lost section) and
its run-log row's `error` adds `N request(s) lost to the network`. A rebuild
compares companies by that count: a target whose number dropped while it lost
requests is the network, not the code. The other SEC runners (Exhibit 21, 13F,
acquisitions, holdings) get the log line, not the count.

---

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
- **Departures are closed only where EDGAR states them.** A "Former …" Form 4,
  one with the box "no longer subject to Section 16", or an 8-K Item 5.02 naming
  the person; a director who simply stops filing is not closed, because silence
  is not a statement. A former insider whose
  "Former …" filing has left the 15-month window is not read at all: a fresh
  database keeps a departed officer only while that filing is in the window.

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
