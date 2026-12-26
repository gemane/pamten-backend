# SEC EDGAR: Industry code, Form F-6 and Form D

Part of [the SEC EDGAR scraper notes](../sec_edgar_scraper.md) — the filer's SIC code, a foreign issuer's ADS CUSIP, private-company boards.

- [Industry — the filer's SIC code](#industry--the-filers-sic-code)
- [Form F-6 — a foreign issuer's ADS CUSIP (`sec_f6.py`)](#form-f-6--a-foreign-issuers-ads-cusip-sec_f6py)
- [Form D — private-company boards (`sec_formd.py`)](#form-d--private-company-boards-sec_formdpy)

---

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
`industry_fill.NO_FILER_RECORD_RECHECK_DAYS` (90) days, then asks again — such a
vehicle can start filing, and a CIK that has a filing list again loses the mark.
Only a 404 marks; a 429, a 5xx or a timeout is a failed request and is asked
again at the next fill (findings item 210). The summary counts both: "N CIK(s)
newly without a filing list of their own, M left alone until their recheck".

---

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
  depositary shares* in [`13f.md`](13f.md)). No filing is read for the ratio's sake.

Measured on dev's 142 scraped filers with a CIK: three state one — NESTLE SA
(641069406; the bridge joins it with GLEIF's Nestle S.A.), Alibaba (01609W102,
confirming the LEI it holds), Unilever PLC (904767704, an ADS GLEIF does not
map). Wesfarmers' six F-6 filings leave the CUSIP blank (an unsponsored
programme): nothing is written, never a guess. The 13F reader gains too: it
searches info tables by every code in `cusips`, and 13F managers report an
ADR by its ADS CUSIP.

---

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
