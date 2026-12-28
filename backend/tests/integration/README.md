# Integration tests (real ArcadeDB)

The main test suite fakes the database at the `db.get_session()` seam — fast, but
blind to two classes of bug that only appear against a real ArcadeDB:

1. **Cypher dialect.** ArcadeDB's Cypher engine rejects constructs Neo4j accepts
   (list literals, list indexing, `UNWIND`, `COALESCE`, …).
2. **Result shape.** The real `_Record` has no `keys()`, so `dict(rec)` on a whole
   row raises — you must read columns with `rec["x"]` / `rec.get("x")`.

Both of these shipped to production once (the `/sources/entity` provenance
endpoint 500'd on each) because the mocked tests couldn't see them. These tests
run the real read/write Cypher end-to-end, so they catch that class of bug.

> The faithful mocked fixture (`tests/conftest.py` wraps rows in the real
> `_Record`) now catches bug #2 in the fast suite too. These integration tests
> are what catch **#1**.

They also ask the database how it finds the rows of every statement the app sends, and
fail when a lookup reads a whole table: see
[How a statement finds its rows](../../../docs/development.md#how-a-statement-finds-its-rows).

## Run

**With the development database.** When it runs (`docker compose up -d --wait`, the
[README](../../../README.md#getting-started)), nothing else is needed. Each test creates a
database of its own beside yours and drops it again; `owlgraph`, the one you work with, is
not touched. From `backend/`:

```bash
ARCADEDB_IT_URL=http://localhost:2480 ARCADEDB_IT_PASSWORD='RootPass123!' \
    python -m pytest tests/integration -n auto
```

One file or one test works the same way, and is what you want while writing it:
`python -m pytest tests/integration/test_full_profile_it.py`.

**With a throwaway one.** `./arcadedb-it.sh test` starts an ArcadeDB, runs this
suite against it, and tears it down. Or drive it in steps: `arcadedb-it.sh start`
(prints the `ARCADEDB_IT_*` exports) / `stop` / `status`. It takes the same port as the
development database: stop that first, or give this one another (`ARCADEDB_IT_PORT=2481`).
The script falls back to `sg docker` when the daemon socket needs group membership, so it
works on a fresh `usermod -aG docker` without a re-login. The manual steps below are
equivalent.

Start a throwaway ArcadeDB with Docker:

```bash
docker run -d --rm --name arcadedb-it -p 127.0.0.1:2480:2480 \
    -e JAVA_OPTS="-Darcadedb.server.rootPassword=RootPass123!" \
    arcadedata/arcadedb:26.10.1
```

Publish the port on `127.0.0.1` only, as above and as the script does. A
mapping without an address (`2480:2480`) publishes it on every address of the machine, and Docker's own
packet rules pass a host firewall such as `ufw`: on a server with a public
address the throwaway database, whose password stands in this file, was
reachable from the internet whenever it ran (found 2026-12-09). The CI job
keeps the bare mapping: its service container lives on a runner nobody can
reach.

Point a **dedicated** env at it (separate from `ARCADEDB_*` so these
create/drop-database tests can never hit production), then run:

```bash
export ARCADEDB_IT_URL=http://localhost:2480
export ARCADEDB_IT_USERNAME=root
export ARCADEDB_IT_PASSWORD='RootPass123!'

pytest tests/integration -v -n auto     # one worker per core; each test owns its database
```

Each test gets a fresh, isolated database (`owlgraph_it_<random>`) that is dropped
on teardown. Each worker has one more, `owlgraph_it_plans_<random>`, for the plans.

> **Note:** ArcadeDB enforces a password policy — a weak root password (e.g.
> `playwithdata`) is rejected and the server falls back to an interactive
> prompt. Use a strong one (upper + lower + digit + symbol).

## Run without Docker (standalone server)

No Docker? Run ArcadeDB as a standalone Java app (needs a JRE 17+):

```bash
# Download + extract ArcadeDB (github.com/ArcadeData/arcadedb/releases), then:
JAVA_OPTS="-Darcadedb.server.rootPassword=RootPass123!" \
  arcadedb-*/bin/server.sh < /dev/null &

export ARCADEDB_IT_URL=http://localhost:2480
export ARCADEDB_IT_USERNAME=root
export ARCADEDB_IT_PASSWORD='RootPass123!'
pytest tests/integration -v
```

## Default behaviour

Without `ARCADEDB_IT_URL`, every test here is **skipped**, so `pytest` stays green with no
ArcadeDB. CI runs them on every pull request, in the job `Integration (real ArcadeDB)`.
