# Lessons: Being a good client: requests, caps, caches and failures

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Politeness](#politeness)
- [Asking](#asking)
- [Caches](#caches)
- [Caps and samples](#caps-and-samples)
- [A failure is not an empty answer](#a-failure-is-not-an-empty-answer)
- [Watching the source](#watching-the-source)

## Politeness

- [ ] **Rate limit and identify yourself** — `REQUEST_DELAY` after every request, a real
      `User-Agent` with a contact address. Registers block anonymous scrapers, and rightly.
      **And one pause for all who ask.** The sleep after a request spaces out one reader's
      requests, and the source counts what comes from our address: three look-ups at once
      asked three times as fast. Each source has one `Pace` (`app/scraper/pace.py`) that
      every request waits for, a repeated one too; `tests/scraper/test_pace.py` asks each
      client twice at the same moment.

- [ ] **Reuse one pooled HTTP client.** A per-request client re-resolves DNS every time,
      and on this host that made SEC scraping look broken: every fresh connection spent
      ~6s failing over a dead IPv6 route to sec.gov. `curl` looked fine and will mislead
      you — see the host IPv6 note in the ops docs.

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
      **And a third place: the body of a 200.** Wikidata's action API says "Search is currently
      too busy" with status 200 and an error object. The helper that raises on such a body
      stood behind the one that retries, so "not now" ended the read at the first asking:
      32 times in the rebuild of 2026-12-22b, and Tiger Global had no LEI that night
      (findings item 342). List the source's "ask again" codes and let the retry read them;
      every other error code is an answer.
      **Every request goes through the one helper:** three SEC calls used the client directly
      and got no retry at all, and the DEF 14A reader (`proxy_statement.py`) had its own
      `httpx.get` with no status check, so a 503 page was parsed as the filing (findings
      item 42). Grep for the client's raw `.get(` and for `httpx.get(` when you add one.

## Asking

- [ ] **Ask for what you already know by key, not through relevance.** A full-text search
      ranks a big filer's one row among thousands at the tail, past any sane sweep; a
      priority list that only reorders what the search returned cannot reach it. Berkshire's
      46 biggest 13F holders were lost this way on 2026-11-01 (findings item 40). When the
      source can filter by id (EFTS: `ciks=`), ask for the known ids explicitly, in batches
      that fit the URL, and log what was selected in the run log, so a loss shows in the
      run, not only in the next rebuild's diff.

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

- [ ] **A statement the source has struck out can still be the one you need: read what is
      struck out before you leave it out.** Wikidata's short form (`wdt:`) passes over
      deprecated statements, which is right for a wrong birth date. But an ISO code stands in
      force on ONE item: "NL" on the Kingdom of the Netherlands, struck out on the Netherlands,
      which every Dutch town and company states, and "DK" is struck out on the Kingdom of
      Denmark, whose citizens Carlsberg's directors are. Seven Danes had no nationality, eight
      birthplaces no country, and nothing said so (findings item 476). For a value that only
      translates another (a code, a unit, a name of a type) ask for the statement whatever its
      rank, list the struck-out ones once and decide on each: six codes, of which "CS" stays out,
      because it stood for two countries.

- [ ] **An amount is a number and a unit: read both from one statement, and keep both.** Wikidata
      states a company's revenue in the company's own currency. The query took the number alone
      and the page put a "$" before it, so Samsung's 333,605.9 billion won read as dollars, and
      with it 25 of dev's 69 companies that have a revenue (findings item 477). Ask for the value
      itself (`psv:`), keep the currency and the year beside the amount, and write, merge and show
      the three together or not at all. And ask which statements the long form (`p:`/`ps:`)
      returns that the short one (`wdt:`) leaves out: a struck-out one (Google's 187,000
      employees were Alphabet's), and one about a part of the company (`P518`: Unilever's
      employees in Germany).

- [ ] **Trust measured behaviour over documented behaviour.** EDGAR's full-text search
      documents 10 results per page and returns ~100, relevance-ordered where date order
      is needed; GLEIF's thumbnail sizes 400 anything off-bucket. Probe the real API once
      and pin what it actually does in a test, with the doc's claim in a comment.

- [ ] **Prefer complete snapshots over delta replay** when a source offers both. Every
      GLEIF publish is a full snapshot back to 2018 — point-in-time state is a download,
      not a fragile chain of thousands of increments.

## Caches

- [ ] **Cache what is immutable, never what is live.** A filing keyed by accession never
      changes and can be kept forever (`sec_cache`); a submissions feed, a search result or
      a daily index grows, and caching it is how a scraper silently stops seeing new records.
      Decide per URL family, in one function, and test both sides of the line.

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

- [ ] **A cache in front of a rate-limited source is not rate-limited itself.** The
      geocoder asks Nominatim once a second, and read its own cache at the same
      one-at-a-time pace: 4,010 addresses, all answered from the shared bucket at
      ~180 ms a read, took 16 minutes of every rebuild for six real requests. Read
      what you already hold several at a time and keep the source's pace for what
      is left (`geo_cache.warm`). Before parallelising, measure which hop is slow
      (the bucket 180 ms, the database 15), run only READS side by side, and read
      ahead exactly what the sequential code would ask — no more.

## Caps and samples

- [ ] **A cap applies to a FIXED order, and only where it saves something.** SPARQL rows come in no
      order; "the first 15 subsidiaries" was a different 15 on each run, and Alcon was Nestlé's
      subsidiary on one rebuild and not the next (findings item 24, 2026-10-31). Sort before
      capping, the records that can be written first, and cap the expensive step (the recursion),
      not the list. One value of several is a cap too: `SAMPLE` and "the first row" gave a person
      one birthplace or the other. Name them all, or choose by a rule.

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

- [ ] **A cap cuts a list in an order somebody chose — and a test says which end it keeps.**
      Wikidata's board seats were cut at 30 in the order the query returned them, which is
      no order: OpenAI's item states 32, seven of them ended in 2023, and the two directors
      who joined last were written one day and gone the next (findings item 269,
      2026-12-16). The CEOs beside them did have a sort, under the comment "current first"
      — its key put the ENDED tenures first, so the graph showed OpenAI's three former
      chief executives and not the serving one, and nobody saw it because no test cut a
      list longer than the cap. Sort before every cap by what the reader wants most (held
      now, then newest), share the one function between sibling lists, and test with a
      list one longer than the cap whose wanted row comes last.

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

- [ ] **A cap shared across queries is spent by the first — measure what each query adds
      before claiming the list covers "whole classes of filers".** The 13F sweep's 2,500
      across [class-A CUSIP, class-B CUSIP, name] is 2,466 class-A for Berkshire; the other
      two add nothing to the pool, and no holder is lost only because the known filers are
      asked by CIK per query and the non-known sample is first-seen order anyway. Say which
      query the sample comes from, and read a skipped query's total so the reported count is
      not the first query's (findings item 53, 2026-11-04).
      **Measuring was not enough: the first query is whichever the database happened to hold.**
      Seven weeks later an estate's 13D named class A, and Berkshire's 358 holders were 186 —
      taken at first for requests lost to EDGAR, which had failed the same night (item 331).
      Give each query its own cap, and test a reader from every starting state it can meet:
      the same answer with one identifier stored, the other, both or none (findings item 356,
      2026-12-24). The test of the starts found more than the cap — a run that learned an
      identifier kept what it had read before knowing it.

- [ ] **A capped list must not be cut before it is filtered.** The 13D/G holder list
      read one 100-entry browse page and dropped the company's own filings after the
      cut: a bank's page was 98 outbound to 2 inbound, and every filing the company made
      pushed an old holder off the end — so the result depended on the scrape date
      (findings item 49). Page until the FILTERED list is long enough (or the feed ends),
      cap the pages, and keep a separate budget for the requests the items cost.

- [ ] **A cheap filter stands for a question; check the cases where its answer and the
      question's differ.** "The accession number starts with the company's CIK" stood
      for "the company filed this about somebody else", and saved opening a bank's
      hundred outbound filings. It is also true of a statement ABOUT the company that
      the company's filer account submitted for a founder or a family: Norman D.
      Schwartz's six 13D/As on Bio-Rad since 2025, none read, 111 statements at 39 of
      dev's issuers (findings item 327). The accession prefix names the account that
      SUBMITTED a filing, not who it is from or about. Found only because a second source
      (EDGAR's full-text index) listed a statement the feed's reader never showed —
      compare a filtered list with an independent listing of the same thing, and count
      what the filter drops by kind before trusting it. And look at every field of the
      entry before building a stand-in: each entry of the feed had carried the answer all
      the time, the SEC file number of the company it is about, and none where the company
      reports on somebody else. It also gives a list of its own (`filenum=`), without which
      BlackRock's holders were out of reach behind a thousand of its own reports (findings
      item 485).

## A failure is not an empty answer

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

- [ ] **A "not found" from the source can be a state, not a failure.** EDGAR keeps no
      filing list for a co-reporting vehicle's CIK; the industry fill warned "SIC
      lookup failed … 404" for the same ten CIKs every rebuild (findings item 210).
      Tell a 404 from a failed request, remember it with the day it was seen, and let
      the mark expire — the vehicle can start filing.

- [ ] **A handler that classifies a failure must survive the failure it did not
      expect.** `objectstore.get` absorbs every error and tells a missing key from an
      outage by reading `exc.response["Error"]["Code"]` — `getattr(exc, "response",
      {})` assumed an exception either has a dict there or none at all. botocore's
      read timeout has the attribute, set to `None`; the classifier raised, the
      best-effort cache crashed the import's geocoding, and the rebuild of 2026-11-26
      stopped in step 3. Test the handler with the real exception classes of the
      library (a timeout, a connection error, an error without its body), not only
      with a `RuntimeError` and the one answer you expect.

- [ ] **A narrower main path is a test of its fallback — test the fallback with the names it will get.**
      The person-centric Form 4 lookup searched EDGAR with "Robyn Denholm", and EDGAR matches its
      own surname-first spelling from the start, so it had never found a Wikidata-named person;
      the 50-document cap covered for it, and the 15-month window exposed it (findings item 29,
      2026-11-01). Search a register in the register's own name order, and check a fallback's
      hit rate on real inputs when the path in front of it shrinks.

- [ ] **A 200 is not an answer until its body says so: read the source's own "did I finish"
      fields, and treat a body without the expected object as a failure.** EDGAR's
      full-text index is a search cluster behind a gateway. It answers 200 with its own
      error as the body (`{"errorType": "ConnectionError", "errorMessage": "getaddrinfo
      EBUSY …"}`, no `hits`), and every answer carries `timed_out` and `_shards` (50 of
      50). The callers read `hits.hits or []`, so each of these was "nothing filed". The
      rebuild of 2026-12-20 lost the statements filed before the ownership table at
      Wealthfront, USA Rare Earth and Freshpet; three searches had timed out in that
      step, each "answered" on the retry, nothing was logged as lost, and the step
      reported 0 failed. The error body was caught live the next day by printing a raw
      answer instead of the parsed one. One reader for the index now (`sec_client.search`):
      an error body, a search that timed out, missing shards, and no hits to a request
      that had to be retried are each asked once more and then raised as a lost request,
      so "not answered" reaches the caller's existing handler (findings item 320,
      2026-12-21). When a source is asked through one helper per call site, the check
      belongs in the helper: six call sites read this index.
      Wikidata's action API has such a field too: it cuts an answer at 12.5 MB, says so in
      `warnings` alone and leaves out the items that did not fit. Of 42 countries asked for with
      all their statements 33 came back, and the suggestions report knew no code for Mexico,
      India or South Korea (2026-12-30; `_api_json` raises). Ask for what you need alone: the
      42 codes are a few kilobytes from the query service.

- [ ] **Which errors get the retry is decided per endpoint, by what was seen to pass on
      a second asking, and a comment that calls an error "deterministic" carries its
      date.** The SEC client asked again after a 429, a 503 and a stall, and passed a 500
      straight to the caller. For the archive that is right. EDGAR's full-text index is a
      gateway in front of a search cluster, and its 500 lasts minutes: in the rebuild of
      2026-12-22 fifteen 13F searches for Berkshire's holders got one between 04:13 and
      04:16, none was asked again, and the run wrote 278 holders where two days before
      it wrote 375. Asked the next morning, every one of those pages answered, and a 500
      met during that probe answered two seconds later. The 13F reader's own comment
      said the index "500s deterministically on deep pagination" (SpaceX's page at
      offset 30, measured months earlier); that page answers now. The index's 5xx gets
      the one retry (`sec_client._asked_again`, findings item 331). **How many retries is
      counted, not guessed:** compare how often the retry fails with how often the first
      asking does. Where the two are the same (the index: 33 of 160 and 7 of 33) the errors
      are independent, each further asking cuts the loss by that factor, and a job of eighty
      requests needs three to be whole; where the retry fails far more often the source is
      down, and asking on only holds it down (findings item 344).

## Watching the source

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

- [ ] **Filter, then cap — a row the loop skips must not take a place.**
      The CEO loop cut the list at three and THEN skipped the rows it cannot write (no
      label, an item that is no human being). Unilever's Wikidata item states its serving
      chief executive as an item that is no person: it took the first of the three places,
      was skipped, and the graph held two CEOs — Paul Polman, the fourth row, was gone
      (findings item 274, the rebuild of 2026-12-16b). Wherever a `[:CAP]` stands before
      `continue`, move the test into the list the cap cuts.
