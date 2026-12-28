# For coding assistants

[`CONTRIBUTING.md`](CONTRIBUTING.md) holds for you as well. Read it first. What an assistant needs
beside it:

## Commands

All of them in `backend/`, with its `venv` active:

```bash
python -m pytest tests/test_person_names.py   # one file; the whole suite: tests -n auto
ruff check .
lint-imports --no-cache
docker compose up -d --wait                   # the database for the next line
ARCADEDB_IT_URL=http://localhost:2480 ARCADEDB_IT_PASSWORD='RootPass123!' python -m pytest tests/integration/test_full_profile_it.py
```

The whole integration suite can take half an hour. While you work, run the files of the area you
change; CI runs them all.

## How the code is built

- [`docs/overview.md`](docs/overview.md) follows one filing through the code and names the functions of every
  step. Find the step your change belongs to before you search.
- `app/scraper/` reads the sources and writes the graph, `app/routers/` answers the page. The first
  imports nothing from the second; what both need stands in `app/*.py`.
- One rule stands in one place. Before you write a helper for a name, a date, a stake, an id or
  a merge, look for the one there is.
- Most properties are written in several places and read in several. When you change one of them,
  search for the others by the property's name.
- A test that is green says little until it has been red: take your change out, see the test
  fail, put it back.
- Lines are laid out by hand. Run no formatter over a file, and change no line that has nothing
  to do with your topic.

## What you leave alone, unless the maintainer says otherwise

- Every database and every API that is not on this computer.
- The switches of the scrapers. To see how a source answers, use the stored pieces of real filings
  in the tests.
- The generated `requirements*.txt`.
- The skills in `.claude/skills` (`rebuild`, `finding`, `finding-auto`). They are the maintainer's
  and work on one server only, with scripts and notes that are not in this repository.
- Pushing, opening a pull request or an issue, until the person you work for has asked for it.
