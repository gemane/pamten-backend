# Lessons: ArcadeDB queries

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Queries](#queries) — 12

## Queries

- [ ] **In ArcadeDB SQL an edge's endpoint is `@out` / `@in`, not `out` / `in`.**
      `SELECT out.id …` answers null for every edge without an error, so a lookup
      by endpoint silently matches nothing; `@out.id` works. Verify a new edge
      query against a real ArcadeDB, where a mock would have returned what you
      expected.

- [ ] **Every Cypher anchor by id names its label** — `(n:Entity {id: $id})`, never
      `(n {id: $id})`. Without the label ArcadeDB cannot use the per-type id index and
      scans every vertex type: invisible on the dev graph, >400 s on the full import
      (28M vertices), where one such anchor in the profile's voting-groups query turned
      every company page into a timeout. When you do not know whether an id is a
      company or a person, ask `app.db.anchors.node_label()` (two indexed reads) or
      carry `labels(n)[0]` back from the read that found the node. A source-scanning
      test (`tests/test_cypher_anchors.py`) fails the suite on any unlabelled anchor.

- [ ] **The node you know is written first.** ArcadeDB starts a pattern it cannot plan at
      the node that stands first, so `MATCH (x)-[r:OWNS]->(c:Entity {id: $id})` names its
      label and still walks from every node of the graph; `MATCH (c:Entity {id: $id})<-[r:OWNS]-(x)`
      starts at the one. Two known nodes get their label both. An `IN` list at the start
      of such a pattern is walked too (326 ms for two ids): give both ends their label, so
      that the planner takes the pattern, or ask per id. "Who controls whom among these 314
      owners" took 5.3 s on a graph of 262,000 companies, on every company page, and takes
      12 ms now (findings item 413).

- [ ] **No index holds an edge's ends.** `SELECT … FROM OWNS WHERE @in.id = :id` is right,
      names its id and reads every edge there is. Start at the node and take its edges:
      `FROM (SELECT expand(inE('OWNS')) FROM Entity WHERE id = :id)`, which is
      `app.db.anchors.edges_sql("OWNS", "in")`. Twelve places had the first form, the
      table pass, the dissolution and the death rule among them: 243 ms against 6 on that
      graph, and an import of the registers has fourteen million edges (findings item 413).

- [ ] **With two conditions that each have an index, ask one after the other.** The planner
      takes every index that is not unique for a tenth of the table, so between a name and
      a country it chooses as it likes, and took the country: all companies of the United
      States for one name. In Cypher a `WITH e` between the two settles it
      (`WHERE e.name_normalized = $n WITH e WHERE e.country = $c`), in SQL a subquery with
      the narrow one inside. Never put the broad one in the braces of the pattern
      (`(e:Entity {address_normalized: $k}) WHERE e.id IN $ids` read the whole building).

- [ ] **"Who has this in their list" needs an index over the list's elements, asked in SQL.**
      A plain index on a list is keyed by the whole list and serves nobody. Declare the
      property `LIST`, put it into `db.schema._BY_ITEM` (`CREATE INDEX … (aliases BY ITEM)`;
      the catalog calls it `Person[aliasesbyitem]`) and ask `aliases CONTAINS :name`;
      Cypher's `$name IN p.aliases` uses neither. For months three comments said an index
      served this lookup, and it read every person (findings item 413). A comment about a
      plan is worth nothing without the plan beside it.

- [ ] **A page that has to read the whole graph keeps its answer; a fallback that reads it
      has a limit.** The map's numbers per country are a count over every company, so
      they go through `app.kept_answers.kept`: quick ones are never kept, dear ones for a
      hundred times what they took, and nobody waits for the next. The search for a part of
      a name, which runs when the index finds nothing, stops at 250,000 companies: beyond
      that a mistyped name would cost half a minute (findings item 413).

- [ ] **Let the database say how it finds the rows; the rows themselves will not.** Every one
      of the lookups above had passed its tests for months. The integration tests now have
      each statement explained and fail on a lookup that reads a whole table
      ([How a statement finds its rows](../development.md#how-a-statement-finds-its-rows)).
      For one by hand: `EXPLAIN` before the statement, in Cypher and in SQL. `NodeIndexSeek`
      and `FETCH FROM INDEX` are lookups, `NodeByLabelScan`, `FETCH FROM TYPE` and
      `FETCH FROM INDEX VALUES` read everything. "Using Traditional Execution" says nothing
      about how: the first `MATCH NODE` line must be the node whose id you gave.

- [ ] **Walk a big type through `app.db.paging.iter_id_pages`, never by `@rid > last`
      or `SKIP`.** Both of those are a full scan per page — fine on the dev subset,
      hours on 14M rows. The pager reads bounded ranges of the `id` index (a lower
      AND an upper bound on every page: ArcadeDB 26.7.3 crashes on a one-sided
      ascending range over a big index) and stops only on an empty page (LIMIT counts
      stale index entries, so a short page is not the last one). Measured: 28M
      vertices in 12 min. Pin any new query's plan with `explain_sql()` in an
      integration test — `FETCH FROM INDEX`, never `FETCH FROM TYPE`.

- [ ] **A `<>` on a nullable property needs an `IS NULL OR` beside it.** ArcadeDB 26.10.1
      made comparisons three-valued, as SQL has them: `type <> 'voting_group'` no longer
      matches a row with no type (26.7.3 matched it), and five readers silently dropped the
      1,298 typeless entities of the dev graph. That fence is gone — a voting group is its
      own vertex type since 2026-10-26, which is the better fix: a thing that is not an
      entity should not be one — but the rule stays for any negative test on a property
      that may be absent: write it as `(p IS NULL OR p <> …)`.

- [ ] **Two queries that feed one function take their columns from one list.** The duplicate
      check fetches its candidates by Cypher and, for a longer spelling, by SQL. The SQL named
      ten columns, the Cypher twelve; the match keys were added to the second alone, and a
      missing column is no error, it is an empty value (findings item 355). Build both
      statements, and the row they are read into, from the same tuple.
- [ ] **Never assert equality on `search_text`.** It has a FULL_TEXT index, so
      `WHERE search_text = 'Apple Operations…'` behaves as a *token* match and counted
      three "Apple" rows where one exact row was meant. Count on `name` or an id.
