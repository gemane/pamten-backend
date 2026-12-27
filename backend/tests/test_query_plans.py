"""The parts of the integration tests' judge that need no database
(tests/integration/query_plans.py): what a statement names, who sent it, what is
one statement of a script, and when a test is told. What the judge makes of a
real plan: tests/integration/test_query_plans_it.py."""
import importlib
import inspect

import pytest

from tests.integration import query_plans as plans

SCAN = "+ FETCH FROM TYPE OWNS WITH FILTER ()"
INDEX = "+ FETCH FROM INDEX Entity[id] ()\n  id = :id"


@pytest.mark.parametrize("language, statement, named", [
    ("cypher", "MATCH (e:Entity {id: $id}) RETURN e.name AS name", {"id"}),
    ("cypher", "MATCH (e:Entity) WHERE e.name_normalized IN $keys RETURN e.id AS id", {"name_normalized"}),
    ("cypher", "MATCH (p:Person) WHERE $n IN p.aliases RETURN p.id AS id", {"aliases"}),
    ("cypher", "MATCH (e:Entity) WHERE $n STARTS WITH (e.name_normalized + ' ') RETURN e.id AS id", {"name_normalized"}),
    ("sql", "SELECT @out.id AS owner FROM OWNS WHERE @in.id = :id AND until IS NULL", {"id"}),
    ("sql", "SELECT FROM (SELECT expand(inE('OWNS')) FROM Entity WHERE id = :id) WHERE until IS NULL", {"id"}),
    ("sql", "UPDATE Claim SET from_id = :new WHERE claim_key = :k", {"claim_key"}),
    # what a statement returns, sets, creates or compares with another column is not what it looks for
    ("cypher", "MATCH (e:Entity) WHERE e.country = $c RETURN e.id AS id, e.name AS name", set()),
    ("cypher", "CREATE (e:Entity {id: $id, name: $name})", set()),
    ("cypher", "MATCH (e:Entity) WHERE e.sec_cik IS NOT NULL SET e.name = $n", set()),
    ("sql", "SELECT id, name FROM Entity WHERE country = :c", set()),
    ("sql", "UPDATE Entity SET name = :n WHERE country = :c", set()),
    ("sql", "SELECT FROM Claim WHERE from_id = to_id", set()),
])
def test_what_a_statement_names(language, statement, named):
    assert plans.names(language, statement) == named


def test_two_readings_of_one_lookup_have_one_wording():
    one = "SELECT  FROM Entity WHERE id = 'lei:529900'\n AND x > 12"
    assert plans.wording(one) == plans.wording(r"SELECT FROM Entity WHERE id = 'it\'s' AND x > 7")
    assert plans.wording("UPDATE #12:3, #12:44 SET a = :a__0") == plans.wording("UPDATE #1:0 SET a = :a__17")
    assert plans.wording("SELECT FROM Entity WHERE id = :a") != plans.wording("SELECT FROM Entity WHERE name = :a")


def test_a_node_an_earlier_step_has_found_is_no_start():
    plan = """Using Traditional Execution (Non-Optimized)
+ MATCH NODE (o:Entity)
+ OPTIONAL MATCH (variables: g, k)
    + MATCH NODE (o)
+ WITH o, count(g) AS n
+ MATCH NODE (g)
+ MATCH RELATIONSHIP (g)-[r:OWNS]->(x)
+ MATCH NODE (x)
"""
    # g is a start: the WITH before it did not carry the first g on
    assert plans._starts(plan) == [("o", "Entity"), ("g", "")]


def test_a_labelled_start_is_looked_up_by_what_the_statement_gives_it():
    unplanned = "+ MATCH NODE (g:VotingGroup)\n+ MATCH RELATIONSHIP (g)<-[r:MEMBER_OF]-(m)"
    for text, whole, index in (("(g:VotingGroup {id: $id})<-[r:MEMBER_OF]-(m)", set(), {("VotingGroup", "id")}),
                               ("(g:VotingGroup)<-[r:MEMBER_OF]-(m) WHERE g.id = $id", set(), {("VotingGroup", "id")}),
                               ("(g:VotingGroup)<-[r:MEMBER_OF]-(m) WHERE g.id IN $ids", {"VotingGroup"}, set()),
                               ("(g:VotingGroup)<-[r:MEMBER_OF]-(m)", {"VotingGroup"}, set())):
        assert plans.reads(f"MATCH {text} RETURN m", unplanned) == (whole, index)
    # the plan's own name for a node the statement gives none
    assert plans.reads("MATCH (:Entity {id: $id})-[r:OWNS]->(x) RETURN x", "+ MATCH NODE (  src0:Entity)") == (set(), {("Entity", "id")})


def test_small_tables_may_be_read_whole():
    assert plans.judge("sql", "SELECT FROM Flag WHERE node_id = :id", "+ FETCH FROM TYPE Flag WITH FILTER ()") is None


class _Sender:
    """A module of the app, as far as the judge can tell."""

    def __init__(self, module: str):
        self.names: dict = {"__name__": module}
        exec("def ask(look, *a):\n    def inner():\n        look(*a)\n    inner()\n", self.names)      # noqa: S102

    def ask(self, *a):
        self.names["ask"](*a)


def _judge(plan: str, whole_table=()) -> plans.QueryPlans:
    return plans.QueryPlans(lambda language, statement, params: plan, whole_table)


PASS, LOOKUP = "SELECT FROM OWNS WHERE until IS NULL", "SELECT FROM OWNS WHERE @in.id = :id"


def test_a_pass_is_told_unless_its_place_is_on_the_list():
    judge = _judge(SCAN, ["app.reports:ask"])
    _Sender("app.reports").ask(judge.look, "sql", PASS, {})
    assert judge.complaints() == []
    _Sender("app.pages").ask(judge.look, "sql", PASS, {})
    (told,) = judge.complaints()
    assert told.startswith("app.pages:ask reads the whole of OWNS:") and "WHOLE_TABLE" in told
    assert judge.complaints() == []                                          # each is told once


def test_a_lookup_is_told_wherever_it_stands_and_in_every_test_that_sends_it():
    judge = _judge(SCAN, ["app.reports:ask"])
    for _ in range(2):                                                       # the plan is asked for once, the verdict stays
        _Sender("app.reports").ask(judge.look, "sql", LOOKUP, {})
        (told,) = judge.complaints()
        assert "reads the whole of OWNS, though it names id" in told and "docs/lessons/arcadedb.md" in told


def test_a_statement_without_a_plan_is_told_and_not_raised_into_the_app():
    def explain(*a):
        raise RuntimeError("[500] no such type")
    judge = plans.QueryPlans(explain)
    _Sender("app.pages").ask(judge.look, "sql", PASS, {})
    assert "has no plan to judge ([500] no such type)" in judge.complaints()[0]


def test_only_the_app_s_statements_are_judged():
    judge = _judge(SCAN)
    judge.look("sql", PASS, {})                                              # this test
    _Sender("tests.scraper.test_x").ask(judge.look, "sql", PASS, {})
    assert judge.complaints() == []
    _Sender("manage").ask(judge.look, "sql", PASS, {})
    assert judge.complaints()


def test_a_script_is_judged_statement_by_statement():
    seen = []
    judge = plans.QueryPlans(lambda language, statement, params: seen.append((language, statement.strip())) or INDEX)
    _Sender("app.importer").ask(judge.look, "sqlscript", "UPDATE Entity SET name = 'a;b' WHERE id = :id__0;\n"
                                "UPDATE Entity SET name = 'c' WHERE id = :id__1;DELETE FROM #1:2;", {})
    assert seen == [("sql", "UPDATE Entity SET name = 'a;b' WHERE id = :id__0"), ("sql", "DELETE FROM #1:2")]


@pytest.mark.parametrize("statement", ["CREATE VERTEX TYPE Entity IF NOT EXISTS", "CREATE INDEX IF NOT EXISTS ON Entity (id) UNIQUE",
                                       "DROP INDEX `Person[aliases]` IF EXISTS", "ALTER PROPERTY Claim.kind MANDATORY true",
                                       "EXPLAIN SELECT FROM Entity", "CREATE EDGE TYPE OWNS IF NOT EXISTS"])
def test_what_has_no_plan_is_not_asked_about(statement):
    asked = []
    _Sender("app.schema").ask(plans.QueryPlans(lambda *a: asked.append(a) or INDEX).look, "sql", statement, {})
    assert asked == []
    _Sender("app.schema").ask(plans.QueryPlans(lambda *a: asked.append(a) or INDEX).look, "sql",
                              "CREATE EDGE OWNS FROM (SELECT FROM Entity WHERE id = :a) TO (SELECT FROM Entity WHERE id = :b)", {})
    assert len(asked) == 1


def test_every_place_on_the_lists_exists():
    """A function that was renamed or removed leaves its line behind, and the
    line would allow whatever takes the name next."""
    listed = [p for places in plans.WHOLE_TABLE.values() for p in places]
    assert len(listed) == len(set(listed))
    for where in [*listed, *plans._PASS_ON]:
        module, function = where.split(":")
        found = importlib.import_module(module)
        for part in function.split("."):
            found = getattr(found, part)
        assert inspect.isroutine(found), where
