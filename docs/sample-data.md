# Sample data

`python manage.py sample-data` fills an empty database on your own computer with 45 companies and
9 people, so that every part of the app has something to show. It takes a few seconds and asks
nobody outside. The data and how it is written: [`backend/sample_data.py`](../backend/sample_data.py).

**Nobody in it exists.** Names and numbers are invented, so a link to a register, to EDGAR or to
Wikidata leads to a "not found" page.

## What to open

In the [frontend](https://github.com/gemane/pamten-frontend#getting-started), which its `.env` points
at your backend. Its start page suggests some of them.

| Search for | What it shows |
|---|---|
| Tesselane Systems | The company to start with, listed in the US. **Owned by**: a voting pact of the founders (the diamond), funds with the history of their stakes, one at "less than 5 %", one dimmed after its last report, one that holds 3.2 % of the 9.9 % it reports (the rest are warrants); with Filters → Minimum stake → Any also a bank and an insider below 1 %. **Subsidiaries**: a holding with four companies below it, a joint venture, one that the newest annual report no longer names. **Executives**: one whose last day is announced. **Timeline**: a takeover and its price, a sale, the former name. |
| Voting group | The founders' pact itself: its parties, and one who died and is no longer in it. |
| Mara Brennigan-Voss | A person with positions, shares and votes; put together from two sources' entries. |
| Quendrel Robotics | A company three levels below Tesselane Systems, bought in 2023. |
| Tesselane Sunamori Sensors | A joint venture, 50 % each, under a Japanese name. |
| Sunamori Electric | Names in another script: found under the Latin name, listed under the Japanese one. |
| Grauwacker Holding | A group of which a foundation holds 92.5 %, with one more level below its two subsidiaries. |
| Grauwacker Antriebstechnik | Insolvency proceedings (under Details). |
| Grauwacker Polska | A holding that is dimmed because nobody keeps its record up to date. |
| Lindwurmtal Werkzeuge | A company merged into another, which is named as its successor. |
| Fennimarch Pumpen | A dissolved company, with the year after its name. |
| Ockelmoor | One group with two listed parents, neither of which owns the other. |
| Tullwick Preserves | The UK registers: owners in bands ("more than 25 %"), directors, a former name, other companies at the same address. |
| Tullwick Holdings | One owner followed by another (in the timeline). |
| Nightjarre Trading | Two companies of the same name, one in the UK and one in Ireland. |
| Samuel Okonjo-Vail | An owner in two companies, joined from two entries of the register. |

The map has a pin for every company with an address, and Tesselane Systems is registered in one
state and run from another.

## Accounts

The password of all four is `Tesselane-Sample-1`.

| Sign in as | Has also |
|---|---|
| `viewer@example.com` | nothing beyond a visitor's view |
| `contributor@example.com` | the Scraper tab's controls |
| `moderator@example.com` | Settings → Flag queue, with two reports in it |
| `admin@example.com` | all of that, the accounts, and Scraper → Review duplicate persons: one pair to decide on, and what was merged already |

## Starting over

The command writes into an empty database only, never beside other data, and deletes nothing:

```bash
docker compose down -v          # deletes the local database
docker compose up -d --wait
python manage.py sample-data
```

## Adding a case

Add a row to the tables at the top of `sample_data.py`, start over, and add what it shows to the
table above; `tests/integration/test_sample_data_it.py` checks the table against the API.

- Take numbers from `lei()`, `cik()` and `item()`, which cannot belong to anybody.
- Look the name up at [GLEIF](https://search.gleif.org/), in the
  [UK register](https://find-and-update.company-information.service.gov.uk/) and at
  [EDGAR](https://www.sec.gov/edgar/search/) first. Good inventions turn out to be real companies.
- Never copy a real company or person into it.
