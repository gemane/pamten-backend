"""The judge of query_plans.py sees on the real database what it is there for.

It reads the text of a plan, and that text is ArcadeDB's to change: after an
upgrade that calls a scan by another word it would let everything pass, and
nothing else would say so. So the lookups that shipped and read a whole table
(findings item 413) are asked of the database again here, beside the forms that
took their place."""
import pytest

from tests.integration.query_plans import EVERY_NODE, judge

pytestmark = pytest.mark.integration

READ_A_WHOLE_TABLE = {
    "an edge by the id at its end, in SQL": (
        "sql", "SELECT @rid AS rid, stake_percent FROM OWNS WHERE @in.id = :id AND until IS NULL", "OWNS"),
    "a pattern that starts at the node nobody named": (
        "cypher", "MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup {id: $id}) WHERE r.until IS NULL RETURN m, labels(m)[0] AS label, r", EVERY_NODE),
    "a second node without its type": (
        "cypher", "MATCH (keep:Person {id: $id}), (x {id: $id}) MERGE (keep)-[nr:RELATED_TO]->(x) SET nr.relation = $n", EVERY_NODE),
    "both ends given, the first without its type": (
        "cypher", "MATCH (a {id: $id})-[r:OWNS]->(b {id: $id}) WHERE r.until IS NULL DELETE r", EVERY_NODE),
    "one of a list's elements, in Cypher": (
        "cypher", "MATCH (p:Person) WHERE $n IN p.aliases RETURN p.id AS id", "Person"),
    "whose name is the beginning of this one": (
        "cypher", "MATCH (e:Entity) WHERE e.name_normalized IS NOT NULL AND $n STARTS WITH (e.name_normalized + ' ') "
                  "RETURN e.id AS id LIMIT 1", "Entity"),
    "a list of ids at the start of a pattern the planner cannot take": (
        "cypher", "MATCH (g:VotingGroup)<-[m:MEMBER_OF]-(x) WHERE g.id IN $ids RETURN g.id AS g, x.id AS x", "VotingGroup"),
}
START_AT_AN_INDEX = {
    "an edge from the node it hangs on, in SQL": (
        "sql", "SELECT @rid AS rid, stake_percent FROM (SELECT expand(inE('OWNS')) FROM Entity WHERE id = :id) WHERE until IS NULL"),
    "a pattern that starts at the node named": (
        "cypher", "MATCH (g:VotingGroup {id: $id})<-[r:MEMBER_OF]-(m) WHERE r.until IS NULL RETURN m, labels(m)[0] AS label, r"),
    "both nodes with their type": (
        "cypher", "MATCH (keep:Person {id: $id}), (x:Entity {id: $id}) MERGE (keep)-[nr:RELATED_TO]->(x) SET nr.relation = $n"),
    "the far end without its type": (
        "cypher", "MATCH (a:Entity {id: $id})-[r:OWNS]->(b {id: $id}) RETURN b.id AS id"),
    "one of a list's elements, in SQL": (
        "sql", "SELECT id FROM Person WHERE aliases CONTAINS :n"),
    "a list of names": (
        "cypher", "MATCH (e:Entity) WHERE e.name_normalized IN $ids AND (e.sec_cik IS NULL OR e.sec_cik = $n) RETURN e.id AS id"),
    "the name, then the country": (
        "cypher", "MATCH (e:Entity) WHERE e.name_normalized = $n WITH e WHERE e.country = $id RETURN e.id AS id"),
    "an edge by its own index": (
        "cypher", "MATCH (a)-[r:OWNS]->(b) WHERE r.psc_self_link IN $ids RETURN a.id AS a, b.id AS b"),
    "a second step from a node the first has found": (
        "cypher", "MATCH (o:Entity {id: $id}) OPTIONAL MATCH (g)-[k:OWNS]->(o) WHERE k.until IS NULL RETURN o.name AS n, count(g) AS c"),
    "the next page of a walk by id": ("sql", "SELECT id FROM Entity WHERE id > :id ORDER BY id LIMIT 100"),
    "a number the database keeps": ("sql", "SELECT count(*) AS n FROM Entity"),
    "a new node": ("cypher", "CREATE (e:Entity {id: $id, name: $n}) RETURN e"),
}
PARAMS = {"id": "e1", "n": "name 1", "ids": ["e1", "e2"]}


@pytest.mark.parametrize("language, statement, table", READ_A_WHOLE_TABLE.values(), ids=READ_A_WHOLE_TABLE)
def test_a_lookup_that_reads_a_whole_table_is_seen(query_plans, language, statement, table):
    kind, what = judge(language, statement, query_plans.explain(language, statement, PARAMS))
    assert kind == "lookup" and what.startswith(f"reads the whole of {table},")


def test_a_lookup_by_a_value_that_very_many_share_is_seen(query_plans):
    """The name and the country in one WHERE: the planner takes an index of the
    two as it likes, and took the country's."""
    statement = "MATCH (e:Entity) WHERE e.name_normalized = $n AND e.country = $id RETURN e.id AS id"
    kind, what = judge("cypher", statement, query_plans.explain("cypher", statement, PARAMS))
    assert kind == "lookup" and "Entity.country" in what


@pytest.mark.parametrize("language, statement", START_AT_AN_INDEX.values(), ids=START_AT_AN_INDEX)
def test_a_lookup_from_an_index_passes(query_plans, language, statement):
    assert judge(language, statement, query_plans.explain(language, statement, PARAMS)) is None


@pytest.mark.parametrize("language, statement, table", [
    ("cypher", "MATCH (e:Entity) RETURN e.country AS country, count(e) AS n", "Entity"),
    ("cypher", "MATCH ()-[r:OWNS]->() RETURN count(r) AS n", EVERY_NODE),
    ("sql", "SELECT FROM OWNS WHERE until IS NULL", "OWNS"),
    ("sql", "SELECT id FROM Entity ORDER BY id", "Entity"),
])
def test_a_pass_over_a_whole_table_is_told_from_a_lookup(query_plans, language, statement, table):
    assert judge(language, statement, query_plans.explain(language, statement, PARAMS)) == ("pass", f"reads the whole of {table}")


def test_a_statement_of_the_app_reaches_the_judge(it_db, query_plans):
    """`it_db` shows it every statement a module of the app sends — and none a
    test sends itself."""
    send = "def lookup(run_sql):\n    return run_sql(\"SELECT stake_percent FROM OWNS WHERE @in.id = 'e1'\")"
    asked_by_a_test: dict = {"__name__": "tests.somewhere"}
    asked_by_the_app: dict = {"__name__": "app.somewhere"}
    exec(send, asked_by_a_test), exec(send, asked_by_the_app)      # noqa: S102 - two modules, one text
    asked_by_a_test["lookup"](it_db.run_sql)
    assert query_plans.complaints() == []
    asked_by_the_app["lookup"](it_db.run_sql)
    (complaint,) = query_plans.complaints()                        # and now it is told, so this test does not fail
    assert complaint.startswith("app.somewhere:lookup reads the whole of OWNS, though it names id:")
