"""Which statements of the app read a whole table: asked of the database, for
every statement the integration tests make the app send.

A lookup that knows the id or the name it wants and still reads a whole table
answers at once on a test's dozen rows, and on dev. On the full registers' 14
million companies it takes a minute. Forty such lookups, in 28 functions, were in
the code on 2026-12-27, one of them on every company page (findings item 413),
and no test could see them: the rows were right.

So `it_db` (conftest.py) shows every statement the app's own code sends to
`QueryPlans.look`, which has the database EXPLAIN it, once per wording, and
judges what the plan says it reads:

1. A statement that NAMES what it looks for — an id, a name, a number
   (`NAMES_ONE`) — may not read a whole table that grows with the registers, nor
   find its rows by a value that a tenth of the graph shares (`SHARED`).
2. A statement that names nothing and reads a whole table is a pass over the
   graph. Its place in the code has to be on the list `WHOLE_TABLE`, with the
   reason; a new one is either put there or written another way.

The test that sent the statement fails when it ends, so an `except Exception` in
the app cannot hide it. How to write a lookup that passes:
docs/lessons/arcadedb.md, "Queries".

The plans come from a database of their own with the app's schema and a few
hundred rows of everything (`seed`): on a test's own handful of rows the planner
may choose another way than on a large graph. On this one it chose as on a copy
of dev blown up to 262,000 companies, but for six statements of 416, and those
six are judged alike on both.
"""
from __future__ import annotations

import re
import sys
import threading
from typing import Callable, Iterable

#: Indexed properties whose value stands for one row, or for a few
NAMES_ONE = frozenset({
    "id", "name", "name_normalized", "full_name", "aliases", "email",
    "lei_id", "sec_cik", "wikidata_id", "companies_house_id", "register_id", "cusip",
    "from_id", "to_id", "node_id", "entity_id", "user_id", "family_id", "psc_self_link",
    "keep_id", "dup_id", "survivor_id", "snapshot_id", "old_id", "new_id",
    "key", "claim_key", "token_hash", "query", "base_url", "search_text",
})

#: Indexed properties whose value a large part of the table can share
SHARED = frozenset({"country", "type", "nace_code", "address_normalized", "source_id", "status", "target_kind",
                    "started_at", "day", "week"})

#: Tables that stay small whatever is imported: accounts and their tokens, what
#: moderators decide, counters and run records. Every other one, a new one too,
#: is taken to grow with the registers.
SMALL = frozenset({
    "Source", "User", "RefreshToken", "RateLimit", "AppSetting", "ImportState", "Peer",
    "Flag", "Suppression", "Pin", "NOT_DUPLICATE", "ScrapeRun", "ScrapeMiss", "WeeklyReport",
    "SearchDemand", "SearchWeek", "UsageCounter", "UsageWeek", "EndpointStat", "SourceCall",
})

#: What reads a whole table on purpose: the reason, and the functions it holds
#: for. On the full registers each of these takes minutes; none of them may be
#: something a visitor's page or the scrape of ONE company waits for, except
#: where the reason says how that is kept short.
WHOLE_TABLE: dict[str, tuple[str, ...]] = {
    "a pass over the whole graph: a finishing step after an import, or a command of manage.py": (
        "app.dissolution:heal_ends_at_dissolution",
        "app.person_dedup:_all_persons",
        "app.same_person:Ties._read_everybody",
        "app.scraper.ch_officers:companies_in_graph",
        "app.scraper.company_share:mark_all",
        "app.scraper.departure_reader_ask:_companies",
        "app.scraper.geocode_backfill:_run_pass",
        "app.scraper.gleif_isin:_nodes_with_cusips",
        "app.scraper.gleif_isin:_other_covers",
        "app.scraper.gleif_rr:mark_registration_day",
        "app.scraper.group_history:write_group_histories",
        "app.scraper.industry_fill:backfill",
        "app.scraper.industry_fill:sync_uk_sic",
        "app.scraper.maintenance:_delete_source_edges",
        "app.scraper.maintenance:_duplicate_keys",
        "app.scraper.maintenance:_former_register_groups",
        "app.scraper.maintenance:bridge_psc_gleif_pairs",
        "app.scraper.maintenance:bridge_sec_lei_pairs",
        "app.scraper.maintenance:count_self_loop_owns",
        "app.scraper.maintenance:find_cross_holdings",
        "app.scraper.maintenance:mark_not_restated",
        "app.scraper.maintenance:mark_ownership_shortcuts",
        "app.scraper.maintenance:mark_stale_ownership",
        "app.scraper.maintenance:wipe_source",
        "app.scraper.merger_share:mark_all",
        "app.scraper.own_lists:_holdings",
        "app.scraper.proxy_footnotes:tables_in_graph",
        "app.scraper.register_history:backfill_former_registers",
        "app.scraper.sec_deals:_holding_windows",
        "app.scraper.sec_deals:mark_all",
        "app.scraper.sec_writer:close_ended_classes",
        "app.scraper.sec_writer:close_held_by_subsidiary",
        "app.scraper.sec_writer:close_reported_by_parent",
        "app.scraper.statement_explanations:statements_in_graph",
        "app.scraper.statement_overlaps:holders_in_graph",
        "app.scraper.statement_overlaps:mark_in_graph",
        "app.scraper.table_pass:_table_issuers",
        "manage:_hard_id_person_ids",
        "manage:cmd_backfill_search",
    ),
    "a report about the whole graph, made by a command or once a week": (
        "app.db.schema:undeclared_properties",
        "app.quality:_contradictions",
        "app.quality:_corroboration",
        "app.quality:_identity",
        "app.quality:_owns_by_source",
        "app.quality:_stale_without_reason",
        "app.weekly_report:_new_relationships",
    ),
    "the federation, which is switched off": (
        "app.routers.federation:build_export",
        "app.routers.federation:federation_status",
    ),
    "the texts a deleted person's name can stand in; a contributor deletes one now and then": (
        "app.node_forget:_forget_co_filer",
        "app.node_forget:_forget_party",
    ),
    "one row per merge, for a contributor's page": (
        "app.merge_undo:snapshots",
        "app.routers.entities:merge_log",
        "app.routers.persons:merge_log",
    ),
    "every merged id at once, at most once a minute": (
        "app.merged_ids:_forwarding_map",
    ),
    "the map's numbers per country, kept for as long as they were dear (app.kept_answers)": (
        "app.routers.entities:_countries",
        "app.routers.entities:get_entities_without_country",
    ),
    "a part of a name, looked for only on a graph of up to 250,000 companies": (
        "app.name_search:_entity_candidate_rows",
    ),
    "the map's list of one country by headquarters or state has no index yet: findings item 419": (
        "app.routers.entities:get_entities_for_country",
    ),
}

EVERY_NODE = "every node"                      # what an unlabelled start reads


# ── what a statement names ───────────────────────────────────────────────────

_ONE = "|".join(sorted(NAMES_ONE, key=len, reverse=True))
_VALUE = r"(?:[$:]\w+|'[^']*'|\[|\(\s*[$:'])"
_NAMES = re.compile(
    rf"(?<![\w.])(?:@?\w+\.)?({_ONE})\s*(?:=|IN\b|CONTAINSTEXT\b|CONTAINS\b|STARTS WITH\b)\s*{_VALUE}"  # e.id = $id, @in.id = :id
    rf"|\{{[^{{}}]*?\b({_ONE})\s*:\s*(?:\$\w+|'[^']*')"                                                 # {{id: $id}}
    rf"|[$:]\w+\s*(?:=|IN\b|STARTS WITH\b)\s*\(?\s*(?:@?\w+\.)?({_ONE})\b")                             # $name IN p.aliases
_CLAUSE = re.compile(
    r"\b(OPTIONAL\s+MATCH|MATCH|(?<!STARTS )(?<!ENDS )WITH|WHERE|RETURN|SET|REMOVE|MERGE|CREATE|DETACH|DELETE|"
    r"ORDER\s+BY|SKIP|LIMIT|UNWIND|ON\s+(?:CREATE|MATCH)\s+SET)\b")


def _conditions(language: str, statement: str) -> str:
    """The part of a statement that says which rows it is about: not what it
    returns, sets or creates."""
    text = " ".join(statement.split())
    if language == "sql":
        text = re.sub(r"\bSET\b.*?(?=\bWHERE\b|$)", " ", text)
        projection = re.compile(r"\bSELECT\b(?:(?!\bSELECT\b|\bFROM\b).)*\bFROM\b")
        while (shorter := projection.sub(" FROM ", text)) != text:
            text = shorter
        return text
    parts = _CLAUSE.split(text)
    return " ".join(word + body for word, body in zip(parts[1::2], parts[2::2])
                    if re.match(r"(?:OPTIONAL\s+)?MATCH|WHERE|MERGE", word))


def names(language: str, statement: str) -> set[str]:
    """The properties of `NAMES_ONE` the statement looks its rows up by."""
    return {prop for hit in _NAMES.finditer(_conditions(language, statement)) for prop in hit.groups() if prop}


# ── what a plan reads ────────────────────────────────────────────────────────

_SCAN = re.compile(r"FETCH FROM TYPE (\w+)|NodeByLabelScan\(\s*\w*:(\w+)\s*\)|FETCH FROM INDEX VALUES (?:ASC|DESC) (\w+)\[")
_INDEX = re.compile(r"index[=:]\s*(\w+)\[([^\]]*)\]|FETCH FROM INDEX (\w+)\[([^\]]*)\]")
_START = re.compile(r"\+ MATCH NODE \(\s*(\w+)(?::(\w+))?\s*\)")
_NODE = re.compile(r"\(\s*(\w+)(?::\w+)?\s*\)")
_KEPT_ON = re.compile(r"\bAS (\w+)|(?:\bWITH(?: DISTINCT)?|,) (\w+)(?=,|$)")


def _starts(plan: str) -> list[tuple[str, str]]:
    """(variable, label or "") of every node an unplanned pattern begins at.
    "MATCH NODE (a)" also stands there for a node an earlier step has found, as
    in "MATCH (a:Entity {id: $id}) OPTIONAL MATCH (a)-[r:OWNS]->(b)": that one
    is no start (1.7 ms), a first one is (275 ms)."""
    known: set[str] = set()
    found = []
    for line in plan.splitlines():
        line = line.strip()
        if not line.startswith("+ "):
            continue
        if (start := _START.match(line)) and start.group(1) not in known:
            found.append((start.group(1), start.group(2) or ""))
        if line.startswith("+ WITH "):                       # only what it names goes on
            known = {a or b for a, b in _KEPT_ON.findall(line)}
        else:
            known.update(_NODE.findall(line))
    return found


def _looked_up(statement: str, var: str, label: str) -> str | None:
    """The property by which a labelled start of an unplanned pattern is found:
    a value in its braces or an equality on it. (An `IN` list there is NOT
    looked up: the start is walked and filtered, 326 ms for 2.) The plan calls a
    node the statement gives no name "src0"."""
    text = " ".join(statement.split())
    written = "" if re.fullmatch(r"(?:src|tgt)\d+", var) else var
    hit = (re.search(rf"\(\s*{written}\s*:\s*{label}\s*\{{[^}}]*?\b({_ONE})\s*:", text)
           or re.search(rf"\b{var}\.({_ONE})\s*=\s*(?:\$\w+|'[^']*')", text))
    return hit.group(1) if hit else None


def reads(statement: str, plan: str) -> tuple[set[str], set[tuple[str, str]]]:
    """(the tables read whole, the indexes used as (table, property)).

    Of a pattern the optimizer cannot plan the text names the nodes it starts
    at, one line each, and not how they are found: an unlabelled one is looked
    for in every table, a labelled one by its index when the statement gives its
    id (`_looked_up`), measured on a graph of 262,000 companies."""
    whole = {next(filter(None, hit)) for hit in _SCAN.findall(plan)}
    if "AllNodesScan" in plan:
        whole.add(EVERY_NODE)
    indexes = {(a or c, b or d) for a, b, c, d in _INDEX.findall(plan)}
    for var, label in _starts(plan):
        if not label:
            whole.add(EVERY_NODE)
        elif prop := _looked_up(statement, var, label):
            indexes.add((label, prop))
        else:
            whole.add(label)
    # "aliasesbyitem" is the index over the list's elements (db.schema.index_name)
    return whole, {(table, prop.split(",")[0].removesuffix("byitem")) for table, prop in indexes}


def judge(language: str, statement: str, plan: str) -> tuple[str, str] | None:
    """("lookup" | "pass", what it reads) for a statement that breaks rule 1, or
    that rule 2 is about; None for any other."""
    whole, indexes = reads(statement, plan)
    whole -= SMALL
    named = names(language, statement)
    if whole and named:
        return "lookup", f"reads the whole of {', '.join(sorted(whole))}, though it names {', '.join(sorted(named))}"
    if whole:
        return "pass", f"reads the whole of {', '.join(sorted(whole))}"
    by = {(table, prop) for table, prop in indexes if table not in SMALL}
    if named and by and all(prop in SHARED for _, prop in by):
        return "lookup", (f"finds its rows by {', '.join(sorted(f'{t}.{p}' for t, p in by))}, which very many share, "
                          f"though it names {', '.join(sorted(named))}")
    return None


# ── who sent it ──────────────────────────────────────────────────────────────

_CARRIERS = ("app.db.arcadedb", "app.database", __name__)
#: functions that send what they are handed: their caller is the place
_PASS_ON = frozenset({"app.merge_undo:_sql", "app.node_forget:_sql", "app.weekly_report:_rows",
                      "app.scraper.maintenance:_batched_delete"})


def place() -> str | None:
    """"module:function" of the app's code that is sending a statement, the
    outer one for a function inside another; None when a test sends it."""
    frame = sys._getframe(1)
    while frame:
        module = frame.f_globals.get("__name__", "")
        if module.startswith("app.") or module == "manage":
            where = f"{module}:{frame.f_code.co_qualname.split('.<locals>')[0]}"
            if module not in _CARRIERS and where not in _PASS_ON:
                return where
        elif module != __name__ and module.startswith("test"):
            return None
        frame = frame.f_back
    return None


def wording(statement: str) -> str:
    """A statement without its literals and numbers: two readings of one lookup
    are one, and so are `:id__0` and `:id__1` of a batch."""
    text = re.sub(r"#\d+:\d+(?:\s*,\s*#\d+:\d+)*", "#", " ".join(statement.split()))
    return re.sub(r"\d+", "0", re.sub(r"'(?:[^'\\]|\\.)*'", "'…'", text))


_NO_PLAN = re.compile(
    r"\s*(?:EXPLAIN|PROFILE|ALTER|DROP|REBUILD|TRUNCATE|BEGIN|COMMIT"
    r"|CREATE\s+(?:(?:VERTEX|EDGE|DOCUMENT)\s+TYPE|(?:UNIQUE\s+)?INDEX|PROPERTY|BUCKET))\b", re.IGNORECASE)
_ONE_OF_A_SCRIPT = re.compile(r"(?:[^;'\"]|'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")+")


class QueryPlans:
    """The judge at work. `explain(language, statement, params)` gives a plan's
    text; `whole_table` the places that may read a whole table."""

    def __init__(self, explain: Callable[[str, str, dict], str], whole_table: Iterable[str] | None = None):
        self.explain = explain
        self._allowed = {p for places in WHOLE_TABLE.values() for p in places} if whole_table is None else set(whole_table)
        self._known: dict[tuple[str, str], tuple[str, str, str] | None] = {}
        self._found: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()

    def watching(self, send: Callable) -> Callable:
        """`arcadedb._post_raw`, with a look at every statement on its way."""
        def watched(endpoint, statement, params, language="cypher", timeout=None):
            self.look(language, statement, params)
            return send(endpoint, statement, params, language, timeout)
        return watched

    def look(self, language: str, statement: str, params: dict) -> None:
        if (sender := place()) is None:
            return
        for one in _ONE_OF_A_SCRIPT.findall(statement) if language == "sqlscript" else [statement]:
            if one.strip() and not _NO_PLAN.match(one):
                self._look_at_one("sql" if language == "sqlscript" else language, one, params, sender)

    def _look_at_one(self, language: str, statement: str, params: dict, sender: str) -> None:
        said = (language, wording(statement))
        with self._lock:
            if said not in self._known:
                try:
                    plan = self.explain(language, statement, params)
                    verdict = judge(language, statement, plan)
                except Exception as exc:  # noqa: BLE001 - said by the test, not raised into the app, which may swallow it
                    plan, verdict = "", ("lookup", f"has no plan to judge ({exc})")
                self._known[said] = verdict and (*verdict, plan)
            verdict = self._known[said]
            if verdict and not (verdict[0] == "pass" and sender in self._allowed):
                self._found[(sender, said[1])] = _complaint(sender, statement, *verdict)

    def complaints(self) -> list[str]:
        """What was wrong with the statements since the last call."""
        with self._lock:
            found, self._found = list(self._found.values()), {}
        return found


def _complaint(sender: str, statement: str, kind: str, what: str, plan: str) -> str:
    steps = [line.rstrip()[:200] for line in plan.splitlines() if "+ " in line][:12]
    return "\n".join([
        f"{sender} {what}:", f"    {' '.join(statement.split())[:600]}", *(f"        {step}" for step in steps),
        "    " + ("Write it another way: docs/lessons/arcadedb.md, \"Queries\"." if kind == "lookup" else
                 "If it has to, put its place on WHOLE_TABLE in tests/integration/query_plans.py, with the reason; "
                 "if not: docs/lessons/arcadedb.md, \"Queries\".")])


# ── the database the plans come from ─────────────────────────────────────────

#: rows of each large table: enough for the planner to prefer an index to a scan
ROWS = 500
_GROUPS, _SOURCES = ROWS // 20, 6              # few, as they are
_ROW = {
    "Entity": lambda i: {"id": f"e{i}", "name": f"Name {i}", "name_normalized": f"name {i}", "country": "US", "type": "company",
                         "sec_cik": f"{i:010d}", "lei_id": f"L{i}", "source_id": "s1", "search_text": f"name {i}"},
    "Person": lambda i: {"id": f"p{i}", "full_name": f"Person {i}", "aliases": [f"P {i}"], "source_id": "s1", "search_text": f"person {i}"},
    "VotingGroup": lambda i: {"id": f"g{i}", "name": f"Group {i}", "type": "voting_group", "search_text": f"group {i}"},
    "Claim": lambda i: {"claim_key": f"c{i}", "kind": "owns", "from_id": f"e{i}", "to_id": f"e{i // 3}", "source_id": "s1"},
    "StakeHistory": lambda i: {"id": f"h{i}", "from_id": f"e{i}", "to_id": f"e{i // 3}", "source_id": "s1"},
    "IndustryCode": lambda i: {"key": f"k{i}", "entity_id": f"e{i}", "scheme": "us-sic"},
    "MergedId": lambda i: {"old_id": f"o{i}", "new_id": f"e{i}"},
    "MergeLog": lambda i: {"id": f"m{i}", "keep_id": f"e{i}", "dup_id": f"o{i}", "kind": "entity"},
    "MergeSnapshot": lambda i: {"id": f"s{i}", "keep_id": f"p{i}", "dup_id": f"q{i}", "survivor_id": f"p{i}"},
    "GeoCache": lambda i: {"query": f"q{i}"},
    "Source": lambda i: {"id": f"s{i}", "name": f"Source {i}"},
}
_FEW = {"VotingGroup": _GROUPS, "Source": _SOURCES}
_EDGES = (("OWNS", "Entity", "Entity"), ("OWNS", "Person", "Entity"), ("HAS_ROLE", "Person", "Entity"),
          ("MEMBER_OF", "Person", "VotingGroup"), ("RELATED_TO", "Person", "Person"), ("SUCCEEDED_BY", "Entity", "Entity"))
_LETTER = {"Entity": "e", "Person": "p", "VotingGroup": "g"}


def seed(run_sqlscript: Callable[..., object]) -> None:
    """Fill the database the plans come from (its schema is there already)."""
    for table, row in _ROW.items():
        for start in range(0, _FEW.get(table, ROWS), 250):
            batch = [row(i) for i in range(start, min(_FEW.get(table, ROWS), start + 250))]
            run_sqlscript("".join(f"INSERT INTO {table} CONTENT :r{k};\n" for k in range(len(batch))),
                          {f"r{k}": r for k, r in enumerate(batch)})
    for edge, one, other in _EDGES:
        for start in range(0, ROWS, 250):
            run_sqlscript("".join(
                f"CREATE EDGE {edge} FROM (SELECT FROM {one} WHERE id = '{_LETTER[one]}{i}') "
                f"TO (SELECT FROM {other} WHERE id = '{_LETTER[other]}{i * 7 % _FEW.get(other, ROWS)}');\n"
                for i in range(start, start + 250)))
