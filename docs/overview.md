# How a filing becomes a line in the graph

Start here when you want to change something. This page follows one publication from its source to the
line on the screen: what happens in each step, where in the code, and where to read more about it.

Nobody types in who owns what. Companies, shareholders and registers have to publish it. The app reads
what they publish, works out who is meant, and draws it.

## The example

Vanguard Capital Management, a fund manager, holds 1,099,168,953 shares of Apple, 7.48 % of all there are.
Whoever holds more than 5 % of a company listed in the US has to tell the SEC, the US stock market
supervisor, and everybody can read it in the SEC's archive, EDGAR. The form is called Schedule 13G, and
[this one](https://www.sec.gov/Archives/edgar/data/320193/000210011926000139/0002100119-26-000139-index.htm)
was filed on 29 April 2026. On the dev site it is the line from Vanguard Capital Management to
[Apple](https://dev.owlgraph.org/#graph/e/lei%3AHWUPKR0MPOU8FGXBT394), until a newer statement replaces it.
There it says 7.4838 %, because the app divides the shares by the total that Apple itself states.

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 260}}}%%
flowchart TD
    visitor(["Somebody opens a company"]) --> ask["<b>1 Ask</b><br/>is the stored answer<br/>good enough?"]
    ask -- "no" --> fetch["<b>2 Fetch</b><br/>SEC EDGAR, Wikidata,<br/>one company at a time"]
    fetch -- "a document" --> read["<b>3 Read</b><br/>without the database"]
    read -- "plain values" --> recognise["<b>4 Recognise</b><br/>who is meant?"]
    recognise -- "two nodes" --> write["<b>5 Write</b><br/>the claim, then the line"]
    write --> db[("<b>The graph</b><br/>ArcadeDB")]
    imports["<b>Import commands</b><br/>GLEIF, Companies House,<br/>a whole register at once"] --> db
    db <--> tidy["<b>6 Tidy up</b><br/>after every scrape<br/>and every import"]
    db --> answer["<b>7 Answer</b><br/>all about one company"]
    ask -- "yes" --> answer
    answer --> draw["<b>8 Draw</b><br/>the page in the browser"]
```

**To follow it yourself,** run the test that sends this statement through steps 1 to 7. It needs the
database and the `venv` of the [README](../README.md#getting-started), and starts from `backend/`:

```bash
ARCADEDB_IT_URL=http://localhost:2480 ARCADEDB_IT_PASSWORD='RootPass123!' \
    python -m pytest tests/integration/test_one_filing_it.py
```

[The test](../backend/tests/integration/test_one_filing_it.py) plays EDGAR, with the real document.
Everything else is the app. Write `breakpoint()` on any line, there or in the app, and look around.

## The steps

### 1. Ask: is the stored answer good enough?

The frontend shows at once what the graph holds (step 7). When the visitor is signed in, it then asks the
backend whether that is good enough. The sources are asked if nobody has asked them about this company
before, if that was more than a month ago, if something got lost on the way the last time, or if the
visitor wants it ("Refresh from sources", at most once a day). Otherwise the stored answer stands, for the
sources are other people's servers.

- Code: [`ondemand.py`](../backend/app/scraper/ondemand.py) (`ensure_scrape`, `decide_scrape`). Which sources
  there are: [`runner.py`](../backend/app/scraper/runner.py) (`run_scrape_all`),
  [`scraper_registry.py`](../backend/app/scraper/scraper_registry.py) (`ScraperSpec`)
- More: [the sources](sources.md), [adding one](scraper-plugin-guide.md)

### 2. Fetch

Each source has a runner that takes it through steps 2 to 5. The SEC knows companies by number, and Apple
is 320193. With that the app asks for the list of the statements about Apple, then for each statement.
Every request to the SEC goes through one function. It keeps to the pace the SEC allows, tries again after
a failure, and notes what stayed without an answer: a lost request must never look like "nobody has filed".

- Code: [`runner_sec.py`](../backend/app/scraper/runner_sec.py) (`run_scrape_sec_edgar`),
  [`sec_edgar.py`](../backend/app/scraper/sec_edgar.py) (`scrape_company`),
  [`sec_client.py`](../backend/app/scraper/sec_client.py) (`_response`)
- More: [the SEC's data](sec_edgar_scraper.md), [lessons about requests](lessons/client.md)

### 3. Read

A reader makes plain values out of the document: who, how many shares, what percentage, as of which day.
Since December 2024 these statements have a field for each value. The older ones are pages laid out for
people, and a reader of their own takes them. How a statement was read is kept with it (`read_from`),
because a field is surer than a sentence. What a document does not say stays empty. A reader does not touch
the database, so its tests need nothing but the document.

- Code: [`sec_13dg.py`](../backend/app/scraper/sec_13dg.py) (`fetch_ownership_filings`, `_read_structured`,
  `_read_cover`)
- More: [reading 13D and 13G](sec-edgar/13dg.md), [lessons about documents](lessons/documents.md)

### 4. Recognise: who is meant?

Is Vanguard Capital Management in the graph already, perhaps under another spelling? First the number
decides, here the SEC's: 2100119. Without a match it is the name, together with the country. But an entry
with another number of the same register is another company, however alike the two names are. If none fits,
a new node is made, and its id is made of the number: `sec:0002100119`. People need more care, because many
share a name: a name alone never makes two entries one person.

- Code: [`graph_writer.py`](../backend/app/scraper/graph_writer.py) (`_upsert_entity_by_name`,
  `_upsert_person_by_name`), [`entity_resolution.py`](../backend/app/entity_resolution.py)
  (`resolve_entity_id`), [`node_ids.py`](../backend/app/node_ids.py) (`mint_node_id`),
  [`same_person.py`](../backend/app/same_person.py) (`own_entry`)
- More: [duplicates](deduplication.md), [lessons about identity](lessons/identity.md)

### 5. Write: the claim, then the line

The **claim** keeps what this source says: the SEC, Vanguard Capital Management, Apple, 7.48 %, and the
link to the statement. Every source has its own claim, so when two disagree, neither is lost. The **line**
(`OWNS`) exists once for each pair while the holding lasts. It carries one answer, that of the source that
ranks highest: an official source before Wikidata, then one that states a percentage before one that does
not.

- Code: [`ownership_filings.py`](../backend/app/scraper/ownership_filings.py) (`_write_ownership_filings`),
  [`sec_writer.py`](../backend/app/scraper/sec_writer.py) (`_upsert_owns_sec`),
  [`claims.py`](../backend/app/claims.py) (`record_claim`),
  [`owns_merge.py`](../backend/app/scraper/owns_merge.py) (`answer_rank`)
- More: [the data model](data-model.md), [lessons about stakes](lessons/stakes.md)

### 6. Tidy up

When a scrape ends, the company gets the day on which it was read, so that step 1 knows it the next time.
Entries that turn out to be one company or one person are joined, the holdings and posts of a dissolved
company are ended, and the address gets its place on the map. Whatever has to look at the whole graph runs
after a big load, as one list of steps in a fixed order (`manage.py finish`).

- Code: [`graph_writer.py`](../backend/app/scraper/graph_writer.py) (`_with_autodedup`),
  [`finishing.py`](../backend/app/finishing.py) (`PROFILES`)
- More: [duplicates](deduplication.md), [running it](operations.md)

### 7. Answer

The frontend asks for one company and gets everything in one answer: who holds it, what it holds, who runs
it, what it was and what it became. This is read from the graph, and no source is asked. The moderators'
corrections are applied here, on the way out, so no scrape can overwrite them.

- Code: [`search.py`](../backend/app/routers/search.py) (`get_full_profile`),
  [`profile.py`](../backend/app/profile.py) (`of_company`, `of_person`)
- More: [the API](api-reference.md), [corrections](verification.md)

### 8. Draw

The frontend has a repository of its own, [pamten-frontend](https://github.com/gemane/pamten-frontend). It
turns the answer into nodes and lines, draws them, and shows the details beside them, with the link to the
statement.

- Code: [`api.ts`](https://github.com/gemane/pamten-frontend/blob/develop/src/services/api.ts)
  (`getFullProfile`),
  [`buildElements.ts`](https://github.com/gemane/pamten-frontend/blob/develop/src/utils/buildElements.ts)
  (`buildElements`),
  [`Graph.tsx`](https://github.com/gemane/pamten-frontend/blob/develop/src/components/Graph.tsx),
  [`NodePanel.tsx`](https://github.com/gemane/pamten-frontend/blob/develop/src/components/NodePanel.tsx)
- More: [what one can do with it](https://github.com/gemane/pamten-frontend/blob/develop/docs/features.md)

## When something on the screen is wrong

Go the way backwards. What does the API answer (step 7)? What do the claims say (step 5)? Did the reader
get the right values out of the document (step 3)? The first step that is wrong is the place for the
change, and for the test that comes with it.

## Registers that are loaded whole

GLEIF, which looks after the worldwide numbers of companies (LEI), and Companies House, the register of the
United Kingdom, publish their registers as files. A command reads such a file from the first entry to the
last and writes in batches. Step 4 is simple there, because every entry brings its number. The result is
the same: nodes, claims and lines.

- Code: [`runner_imports.py`](../backend/app/scraper/runner_imports.py) (`run_import_gleif_lei_cdf`,
  `run_import_gleif_rr`, `run_import_ch_psc`), [`bulk_import.py`](../backend/app/scraper/bulk_import.py)
  (`_BatchWriter`)
- More: [the sources](sources.md), [the commands](operations.md)

## What is in the graph

| What | Types |
|---|---|
| Nodes | `Entity` (a company, a fund, a foundation, a state), `Person`, `VotingGroup` (holders who vote together) |
| Lines | `OWNS` (a holding), `HAS_ROLE` (a post), `MEMBER_OF` (a party of a voting group), `SUCCEEDED_BY` (what a company became), `DUAL_LISTED_WITH` (one group, two listed parents), `RELATED_TO` (two managers that report together) |
| Beside them | `Claim` (what one source says about a line), `StakeHistory` (what a stake was before), `Source` |

- Code: [`schema.py`](../backend/app/db/schema.py) (`ensure_indexes`),
  [`arcadedb.py`](../backend/app/db/arcadedb.py) (`run_query`, `run_command`, `run_sql`)
- More: [the data model](data-model.md), [lessons about queries](lessons/arcadedb.md)

## Words you meet in the code

| Word | What it is |
|---|---|
| issuer, holder, filer | The company whose shares it is about; who holds them; who sent the document |
| CIK, LEI | The SEC's number for whoever files there; the worldwide number of a company or fund |
| 13D, 13G | More than 5 % of a class of shares. 13D for a holder who wants a say in the company, 13G for one who does not |
| Form 3, 4, 5 | What directors, officers and holders of more than 10 % have, buy and sell |
| 13F | What large fund managers hold, four times a year |
| Exhibit 21 | The list of subsidiaries in an annual report |
| PSC | "People with significant control": who controls a British company, mostly with more than 25 % |
