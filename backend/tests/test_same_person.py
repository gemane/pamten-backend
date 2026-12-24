"""The one rule for everything that joins people (`app.same_person`, findings
item 276): what says "two people", what leaves a pair to a human, what two
entries have in common, and what a writer may take for the person it writes.
Pure logic over a small fake of the session; the queries run against a real
ArcadeDB in `tests/integration/test_one_person_rule_it.py`."""
import ast
import re
from datetime import date
from pathlib import Path

import pytest

from app import same_person as sp

APP = Path(__file__).resolve().parents[1] / "app"


def _p(pid="p", name="Nelson Peltz", **extra):
    return {"id": pid, "full_name": name, "aliases": [], "sec_cik": None, "wikidata_id": None, "death_date": None, **extra}


# ── two people for certain ───────────────────────────────────────────────────

@pytest.mark.parametrize("a, b, said", [
    ({"sec_cik": "0000928265"}, {"sec_cik": "0000928265"}, None),
    ({"sec_cik": "0000928265"}, {"sec_cik": "0001345471"}, sp.DIFFERENT_CIK),
    ({"sec_cik": "0000928265"}, {}, None),                                          # no number contradicts nothing
    ({"sec_cik": "0000928265"}, {"wikidata_id": "Q6990685"}, None),                 # two registers' numbers do not either
    ({"wikidata_id": "Q1"}, {"wikidata_id": "Q2"}, sp.DIFFERENT_ITEM),
    ({"name": "Thomas S. Murphy, Jr."}, {"name": "Thomas Murphy", "aliases": ["Thomas S. Murphy, Sr."]}, sp.DIFFERENT_MARK),
    ({"name": "Thomas S. Murphy, Jr."}, {"name": "Thomas S. Murphy"}, None),        # one mark is a doubt, not two people
])
def test_contradiction(a, b, said):
    assert sp.contradiction([_p("a", **a), _p("b", **b)]) == said
    assert sp.contradiction([_p("b", **b), _p("a", **a)]) == said


def test_contradiction_among_three():
    assert sp.contradiction([_p("a", sec_cik="1"), _p("b"), _p("c", sec_cik="2")]) == sp.DIFFERENT_CIK


# ── a doubt ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, day", [
    ("2018-10-15", date(2018, 10, 15)), ("2018-10", date(2018, 10, 31)), ("2018-10-00", date(2018, 10, 31)),
    ("2018-12-00", date(2018, 12, 31)), ("2018", date(2018, 12, 31)), ("1893-00-00", date(1893, 12, 31)),
    ("2026-12-01T00:00:00+00:00", date(2026, 12, 1)), (None, None), ("", None), ("unknown", None), ("2018-02-31", None),
])
def test_the_last_day_a_date_can_mean(value, day):
    assert sp._latest_day(value) == day


@pytest.mark.parametrize("value, day", [
    ("2018-10-15", date(2018, 10, 15)), ("2018-10-00", date(2018, 10, 1)), ("2018-10", date(2018, 10, 1)),
    ("2018-00-00", date(2018, 1, 1)), ("2018", date(2018, 1, 1)), ("2012-12-31T00:00:00+00:00", date(2012, 12, 31)),
    (None, None), ("", None), ("unknown", None), ("2018-02-31", None),
])
def test_the_first_day_a_date_can_mean(value, day):
    assert sp._first_day(value) == day


@pytest.mark.parametrize("sec, wiki, marked, agrees", [
    ("2022-09-25", "2022-09-25", True, True), ("2022-10-26", "2022-09-25", True, True), ("2022-10-27", "2022-09-25", True, False),
    ("2022-08-25", "2022-09-25", False, True), ("2022-08-24", "2022-09-25", False, False),
    ("2018-01-31", "2017-00-00", False, True), ("2018-02-01", "2017-00-00", False, False),     # after the year's last day
    ("2016-12-01", "2017-00-00", False, True), ("2016-11-30", "2017-00-00", False, False),     # before its first
    (None, "2025-00-00", False, True), (None, "2025-00-00", True, False),                      # the SEC's record is a "Jr."
    ("2022-09-25", None, False, False), (None, None, False, False),
])
def test_two_sources_date_one_start(sec, wiki, marked, agrees):
    assert sp._start_agrees({"since": sec}, {"since": wiki}, marked) is agrees


class _Session:
    """Answers the queries of `_filed_after` from {person: [line]}."""

    def __init__(self, lines):
        self.lines, self.asked = lines, []

    def run(self, query, id):
        self.asked.append(id)
        seat = "MEMBER_OF" not in query
        return [r for r in self.lines.get(id, []) if (r["kind"] != "MEMBER_OF") is seat]


def _line(kind="HAS_ROLE", source="sec-edgar", since=None, stated=None):
    return {"kind": kind, "source": source, "since": since, "stated": stated}


FATHER = _p("wd:Q7792882", "Thomas Murphy", wikidata_id="Q7792882", death_date="2022-05-25")


@pytest.mark.parametrize("line, doubted", [
    (_line(since="2022-05-26"), True),                                       # a seat taken after the death
    (_line(since="2022-05-25"), False),
    (_line(since="1986-01-01", stated="2023-05-26"), True),                  # a statement more than a year after it
    (_line(since="1986-01-01", stated="2023-05-25"), False),                 # … an executor's last one may come that late
    (_line("OWNS", since="2022-08-01", stated="2022-08-01"), False),         # a holding's start is a filing day, not a deed
    (_line("OWNS", stated="2024-02-14"), True),
    (_line("MEMBER_OF", since="2023-01-01", stated="2025-07-08"), True),
    (_line(source="wikidata", since="2024-01-01", stated="2026-12-22"), False),   # it dates an undated seat by the day read
    (_line(), False),
])
def test_a_death_before_the_others_filing_is_a_doubt(line, doubted):
    son = _p("sec:0001", "Thomas Murphy", sec_cik="0001")
    said = sp.DIED_BEFORE if doubted else None
    assert sp.doubt(_Session({"sec:0001": [line]}), [FATHER, son]) == said
    assert sp.doubt(_Session({"sec:0001": [line]}), [son, FATHER]) == said


def test_the_living_are_not_read():
    session = _Session({})
    assert sp.doubt(session, [_p("sec:1"), _p("wd:Q1")]) is None and session.asked == []


def test_two_entries_both_dead_are_no_doubt():
    # both say the death; the filings of one are not after the other's
    twin = _p("sec:0001", "Thomas Murphy", death_date="2022-05-25")
    assert sp.doubt(_Session({"sec:0001": [_line(stated="2024-01-01")]}), [FATHER, twin]) is None


@pytest.mark.parametrize("ids, doubted", [
    (("choff:a", "choff:b"), True), (("chpsc:a", "chpsc:b"), True),          # one register, two numbers
    (("choff:a", "chpsc:b"), False),                                         # its two registers list a director who owns
    (("choff:a", "sec:1"), False), (("sec:1", "wd:Q1"), False),
    (("choff:a", "sec:1", "choff:b"), True),
])
def test_one_register_listing_both_is_a_doubt(ids, doubted):
    assert sp.doubt(_Session({}), [_p(i) for i in ids]) == (sp.LISTED_TWICE if doubted else None)


# ── one statement naming both ────────────────────────────────────────────────

class _Memberships(sp.Ties):
    def __init__(self, places):
        super().__init__(session=None)
        self._memberships = places


@pytest.mark.parametrize("mine, theirs, two", [
    (("2024-12-10", "2026-10-28"), ("2024-12-10", "2026-10-28"), True),      # father and son on one cover
    (("2024-12-10", "2025-07-08"), ("2025-07-08", "2026-10-28"), True),      # both named on 2025-07-08
    (("2024-12-10", "2025-07-08"), ("2026-02-18", "2026-10-28"), False),     # spelt otherwise since: "Mr. Raymond Debbane"
    ((None, None), ("2026-02-18", "2026-10-28"), True),                      # undated: no evidence that one follows the other
])
def test_two_parties_of_one_statement_are_two_people(mine, theirs, two):
    ties = _Memberships({"a": {"g": mine}, "b": {"g": theirs}, "c": {"other": mine}})
    assert ties.named_together([_p("a"), _p("b")]) is two
    assert ties.named_together([_p("b"), _p("a")]) is two
    assert ties.named_together([_p("a"), _p("c")]) is False                  # two groups


class _Counting:
    """A session that counts what it is asked and knows nobody."""

    def __init__(self):
        self.asked = []

    def run(self, query, **params):
        self.asked.append(query)
        return []


@pytest.mark.parametrize("person, asked", [
    (_p("choff:abc"), 0), (_p("chpsc:abc"), 0),                               # a UK register's person is in no 13D group …
    (_p("choff:abc", sec_cik="0000928265"), 1),                              # … unless an SEC filer was joined to them
    (_p("sec:0000928265", sec_cik="0000928265"), 1), (_p("wd:Q6990685"), 1),
])
def test_the_namesakes_of_a_register_are_not_asked_for_groups(person, asked):
    """A common name brings hundreds of them into the scan after a scrape."""
    session = _Counting()
    assert sp.Ties(session)._member_of(person) == {} and len(session.asked) == asked


# ── the entry a statement without a number means ─────────────────────────────

def test_the_entry_made_for_such_a_statement_comes_first():
    numbered, other, plain = {"id": "sec:1", "n": 1}, {"id": "sec:2", "n": 2}, {"id": "u", "n": None}
    unnumbered = lambda p: p["n"] is None                                    # noqa: E731
    assert sp._the_one([numbered, other, plain], unnumbered) is plain
    assert sp._the_one([numbered], unnumbered) is numbered
    assert sp._the_one([numbered, other], unnumbered) is None                # father or son: nobody's
    assert sp._the_one([], unnumbered) is None
    assert sp._the_one([{"id": "v", "n": None}, plain], unnumbered)["id"] == "u"    # the same one every time


@pytest.mark.parametrize("name, spellings", [
    ("Brin Sergey", {"brin sergey", "sergey brin"}),
    ("Rachel de Oliveira Maia", {"rachel de oliveira maia"}),
    ("  Nelson   Peltz ", {"nelson peltz", "peltz nelson"}),
    ("Cher", {"cher"}), ("", {""}),
])
def test_the_spellings_of_a_name(name, spellings):
    assert sp._spellings(name) == spellings


@pytest.mark.parametrize("missing", ["name", "source_id", "company_id"])
def test_nobody_is_found_by_a_name_alone(missing):
    asked = {"name": "Nelson Peltz", "source_id": "sec-edgar", "company_id": "sec:0000030697", missing: None}
    assert sp.own_entry(None, asked.pop("name"), **asked) is None            # no query is even sent


# ── no writer has a lookup of its own ────────────────────────────────────────

#: a query that FINDS a Person by the name: an anchor on full_name, or a WHERE
_BY_NAME = re.compile(r":Person\s*\{\s*full_name\s*:|\bWHERE\b(?:(?!\bSET\b|\bRETURN\b).)*\.full_name\s*(?:=|IN\b)", re.S)
#: … among one company's own people, which is what the rule asks of a name
_AT_A_COMPANY = re.compile(r":Entity\s*\{\s*id\s*:")
#: who may ask the whole graph: the rule itself, the check it serves, and a person page's list of namesakes
_THE_RULE = {"same_person.py", "routers/persons.py", "person_identity.py"}


def _strings(source: str) -> list[str]:
    """Every string of a module as one text each, however many pieces or
    placeholders it is written in."""
    inner, out = set(), []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.JoinedStr):
            inner.update(id(v) for v in node.values)
            out.append("".join(v.value if isinstance(v, ast.Constant) else "$x" for v in node.values))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inner:
            out.append(node.value)
    return out


def _finds_by_name(source: str) -> list[str]:
    return [" ".join(s.split())[:120] for s in _strings(source)
            if "MATCH" in s and _BY_NAME.search(s) and not _AT_A_COMPANY.search(s)]


def test_no_writer_finds_a_person_by_the_name():
    offenders = {str(p.relative_to(APP)): found for p in sorted(APP.rglob("*.py"))
                 if str(p.relative_to(APP)) not in _THE_RULE and (found := _finds_by_name(p.read_text(encoding="utf-8")))}
    assert not offenders, ("a Person looked up by the name outside app/same_person.py — pass the company to the person "
                           f"writer instead (findings item 276): {offenders}")


@pytest.mark.parametrize("source, finds", [
    # the shapes that shipped
    ('q("MATCH (p:Person {full_name: $name}) RETURN p.id AS id, p.sec_cik AS cik LIMIT 1")', True),
    ('q("MATCH (p:Person) WHERE p.full_name = $n RETURN DISTINCT p.id AS id LIMIT 3")', True),
    ('q("MATCH (p:Person) WHERE ($wd IS NOT NULL AND p.wikidata_id=$wd) "\n  "OR p.full_name=$full " "RETURN p.id")', True),
    ('q(f"MATCH (p:{label}:Person {{full_name: $name}}) RETURN p.id")', True),
    # not a lookup, or one among the company's own people
    ('q("MATCH (p:Person {id: $id}) SET p.full_name = $full, p.first_name = $first")', False),
    ('q("MATCH (p:Person {id: $id}) WHERE p.source_id = $s AND p.full_name <> $full " "SET p.full_name = $full")', False),
    ('q("CREATE (p:Person {id:$id, full_name:$full})")', False),
    ('q("""MATCH (n)-[r:OWNS]->(c:Entity {id: $cid}) WHERE n.full_name IN $variants RETURN n.id""")', False),
])
def test_the_guard_sees_the_shapes_that_shipped(source, finds):
    assert bool(_finds_by_name(source)) is finds
