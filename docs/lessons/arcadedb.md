# Lessons: ArcadeDB queries

Part of [the new-source checklist](../new-source-checklist.md): the rules of this topic in full, each with
the case that taught it. A box is ticked like the checklist's own — with a command, a test or
a file to point at.

- [Queries](#queries) — 5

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
