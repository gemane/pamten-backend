"""Real-ArcadeDB checks that the schema bootstrap creates what queries rely on.

`ensure_indexes()` is fault-tolerant by design: every statement is wrapped in its
own try/except so one failure never aborts the rest, and an unreachable database
is skipped with a warning. That is the right behaviour for a best-effort startup
hook, but it means a malformed DDL statement is swallowed — the app comes up
looking healthy while a query that should hit an index quietly full-scans instead.
Only a real database can tell us the index is actually there.
"""
import pytest

from app.db.arcadedb import run_sql
from app.db.schema import _EDGE_INDEXES, _INDEXES, ensure_indexes, index_name
from app.person_dedup import ALIAS_PERSON_SELECT

pytestmark = pytest.mark.integration


def _index_names() -> set[str]:
    """The indexes as the catalog names them: "<Type>[<prop>]" ("…byitem]" for
    one over a list's elements)."""
    return {row.get("name") or "" for row in run_sql("SELECT name FROM schema:indexes")}


def test_country_and_type_are_indexed(it_db):
    """The map's drill-down filters Entity.country on every request, and the
    country-scoped search filters it too. Unindexed, each one scans every
    Entity — ~3M rows in the real database."""
    assert {"Entity[country]", "Entity[type]"} <= _index_names()


def test_every_declared_index_actually_exists(it_db):
    """Catches the swallowed-DDL failure mode for the whole list at once, so a
    future addition with a typo cannot pass unnoticed."""
    indexed = _index_names()
    missing = [(v, p) for v, p, _ in _INDEXES if index_name(v, p) not in indexed]
    assert not missing, f"declared but not created: {missing}"


def test_a_database_with_the_index_over_the_whole_list_gets_the_one_over_its_elements(it_db):
    """The step a deployed database takes at the next start (findings item 413):
    the old index goes, the new one is filled from the rows already there and
    follows what is written after."""
    old, new = "Person[aliases]", index_name("Person", "aliases")
    run_sql(f"DROP INDEX `{new}`")
    run_sql("CREATE INDEX ON Person (aliases) NOTUNIQUE")
    assert old in _index_names() and new not in _index_names()
    run_sql("INSERT INTO Person SET id = 'p1', full_name = 'Larry Page', aliases = ['Page Lawrence', 'Lawrence Edward Page']")

    assert ensure_indexes()["failed"] == []

    assert new in _index_names() and old not in _index_names()
    run_sql("INSERT INTO Person SET id = 'p2', full_name = 'L. Page', aliases = ['Page Lawrence']")

    def bear(name):
        return sorted(r["id"] for r in run_sql(f"{ALIAS_PERSON_SELECT}", {"n": name}))
    assert bear("Page Lawrence") == ["p1", "p2"] and bear("Lawrence Edward Page") == ["p1"] and bear("Page") == []
    run_sql("UPDATE Person SET aliases = ['Lawrence Page'] WHERE id = 'p1'")
    assert bear("Page Lawrence") == ["p2"] and bear("Lawrence Page") == ["p1"]


def test_a_country_filter_returns_the_right_rows(it_db):
    """An index that exists but is not used by the query would still be a
    regression, so exercise the actual filter."""
    for i, country in enumerate(["DE", "DE", "GB"]):
        run_sql(
            "INSERT INTO Entity SET id = :id, name = :n, country = :c, type = 'company'",
            {"id": f"e{i}", "n": f"Co {i}", "c": country},
        )
    rows = run_sql("SELECT count(*) AS n FROM Entity WHERE country = 'DE'")
    assert rows[0]["n"] == 2


def test_every_declared_edge_index_actually_exists(it_db):
    """Edge indexes go through a separate code path from the vertex ones.

    `_INDEXES` drives `CREATE VERTEX TYPE`, so an edge cannot be declared there —
    `_EDGE_INDEXES` exists for that, and being a second path it is a second thing
    that can silently fail. `ensure_indexes()` swallows DDL errors by design.
    """
    assert _EDGE_INDEXES, "nothing declared — this test would pass on an empty list"
    indexed = _index_names()
    missing = [(e, p) for e, p, _ in _EDGE_INDEXES if index_name(e, p) not in indexed]
    assert not missing, f"declared but not created: {missing}"


def test_a_psc_edge_is_findable_by_its_link(it_db):
    """The query the Companies House refresh is built on.

    It matches a changed snapshot record to its edge with
    `WHERE psc_self_link IN :links`, in batches of ~1000, then updates by the same
    key. Both need the property queryable on an *edge* type — which is not
    something ArcadeDB's SQL can do through an edge's endpoints, so this is the
    mechanism the whole design depends on. Unindexed it still answers, by scanning
    every OWNS edge per batch; the index is what makes a nightly run minutes
    rather than hours.
    """
    run_sql("INSERT INTO Person SET id = 'p-psc', full_name = 'Ann Owner'")
    for i, link in enumerate(["/company/1/psc/individual/aaa", "/company/2/psc/individual/bbb"]):
        run_sql("INSERT INTO Entity SET id = :id, name = :n", {"id": f"co{i}", "n": f"Co {i}"})
        run_sql("CREATE EDGE OWNS FROM (SELECT FROM Person WHERE id = 'p-psc') "
                "TO (SELECT FROM Entity WHERE id = :cid) "
                "SET psc_self_link = :link, stake_percent = :pct",
                {"cid": f"co{i}", "link": link, "pct": 75 - i * 50})

    hit = run_sql("SELECT psc_self_link FROM OWNS WHERE psc_self_link IN :links",
                  {"links": ["/company/1/psc/individual/aaa", "/company/9/psc/individual/zzz"]})
    assert [r["psc_self_link"] for r in hit] == ["/company/1/psc/individual/aaa"]

    # …and an update keyed on it touches exactly that edge, not its sibling.
    run_sql("UPDATE OWNS SET until = '2026-01-31' WHERE psc_self_link = :link",
            {"link": "/company/1/psc/individual/aaa"})
    rows = run_sql("SELECT psc_self_link, until FROM OWNS ORDER BY psc_self_link")
    assert [(r["psc_self_link"], r["until"]) for r in rows] == [
        ("/company/1/psc/individual/aaa", "2026-01-31"),
        ("/company/2/psc/individual/bbb", None),
    ]
