"""Deleting a person or a company removes every row that names it by id
(findings item 129), against a real ArcadeDB: `DETACH DELETE` takes the node
and its edges, and the claims, stake history, industry codes, forwarding rows,
merge log, flags and pins are rows no edge holds. A suppression stays — it is
what keeps the record hidden when the next import writes it again. And a
person's name goes from the texts of other records that hold it without an id."""
from datetime import datetime, timezone

import pytest

from app import analytics, co_filers, media, node_forget, voting_groups
from app.claims import record_claim
from app.db.arcadedb import run_sql
from app.routers.entities import delete_entity
from app.routers.persons import delete_person
from app.person_merge import merge_person_records
from app.scraper import ondemand
from app.scraper.edge_schema import COUNTED_IN
from app.searchable import searchable

pytestmark = pytest.mark.integration

_USER = {"role": "contributor"}

#: every type that names a node by id, with the columns that do — written out
#: here, not read from the module, so a column the cleanup forgets shows
_NAMES = (("Claim", ("from_id", "to_id")), ("StakeHistory", ("from_id", "to_id")), ("IndustryCode", ("entity_id",)),
          ("Flag", ("node_id", "from_id", "to_id")), ("Pin", ("from_id", "to_id")), ("MergeLog", ("keep_id", "dup_id")),
          ("MergedId", ("old_id", "new_id")), ("MergeSnapshot", ("keep_id", "dup_id", "survivor_id")),
          ("ScrapeRun", ("entity_id",)), ("Suppression", ("node_id", "from_id", "to_id")))


def _naming(node_id: str) -> dict:
    """How many rows of each type still name this id."""
    out = {}
    for table, cols in _NAMES:
        where = " OR ".join(f"{c} = :id" for c in cols)
        out[table] = run_sql(f"SELECT count(*) AS c FROM {table} WHERE {where}", {"id": node_id})[0]["c"]
    return out


def _row(it_db, table: str, **props):
    body = ", ".join(f"{k} = '{v}'" for k, v in props.items())
    run_sql(f"INSERT INTO {table} SET {body}")


@pytest.fixture
def forgotten_images(monkeypatch):
    """The object store is the outside world here: record what would be removed."""
    calls = []
    monkeypatch.setattr(media, "forget", lambda kind, node_id: calls.append((kind, node_id)))
    return calls


def _graph(it_db):
    """Two persons and two companies, each named by every kind of row; the
    bystanders (p-other, co-other) share rows with nobody who is deleted."""
    for eid in ("co-a", "co-other"):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{eid}', type: 'company'}})")
    for pid, name in (("p-gone", "Jane Smith"), ("p-twin", "Jane M Smith"), ("p-other", "Somebody Else")):
        it_db.run_command(f"CREATE (:Person {{id: '{pid}', full_name: '{name}'}})")
    for pid, eid in (("p-gone", "co-a"), ("p-twin", "co-a"), ("p-other", "co-a"), ("p-other", "co-other")):
        it_db.run_command(f"MATCH (p:Person {{id: '{pid}'}}), (e:Entity {{id: '{eid}'}}) "
                          "CREATE (p)-[:HAS_ROLE {role: 'Director', source_id: 'wikidata'}]->(e)")
        record_claim(kind="role", from_id=pid, to_id=eid, source_id="wikidata", role="Director")
    it_db.run_command("MATCH (p:Person {id: 'p-gone'}), (e:Entity {id: 'co-a'}) "
                      "CREATE (p)-[:OWNS {stake_percent: 30.0, source_id: 'sec-edgar'}]->(e)")
    record_claim(kind="owns", from_id="p-gone", to_id="co-a", source_id="sec-edgar", stake_percent=30.0)
    for owner in ("p-gone", "p-other"):
        _row(it_db, "StakeHistory", from_id=owner, to_id="co-a", source_id="sec-edgar", as_of="2025-01-01")
    for eid in ("co-a", "co-other"):
        _row(it_db, "IndustryCode", key=f"{eid}|sic|6770", entity_id=eid, scheme="sic", code="6770")
        _row(it_db, "ScrapeRun", id=f"run-{eid}", source="sec_edgar", target=eid, status="ok", entity_id=eid)
    for n, (kind, node, frm, to) in enumerate((("person", "p-gone", "", ""), ("role", "", "p-gone", "co-a"),
                                               ("person", "p-other", "", ""), ("entity", "co-a", "", ""),
                                               ("role", "", "p-other", "co-other"))):
        _row(it_db, "Flag", id=f"f{n}", target_kind=kind, node_id=node, from_id=frm, to_id=to,
             status="open", note="lives at 1 Example Road")
    _row(it_db, "Pin", id="pin1", target_kind="owns", from_id="p-gone", to_id="co-a")
    _row(it_db, "Pin", id="pin2", target_kind="owns", from_id="p-other", to_id="co-other")
    _row(it_db, "Suppression", id="s1", target_kind="person", node_id="p-gone", from_id="", to_id="")
    _row(it_db, "Suppression", id="s2", target_kind="role", node_id="", from_id="p-gone", to_id="co-a", role="Director")
    _row(it_db, "Suppression", id="s3", target_kind="entity", node_id="co-a", from_id="", to_id="")


def test_a_deleted_person_leaves_no_row_that_names_them(it_db, forgotten_images):
    _graph(it_db)
    merge_person_records("p-gone", "p-twin")      # a merge log row with both names, a forwarding row, a stored copy
    before = _naming("p-gone")
    assert all(before[t] for t in ("Claim", "StakeHistory", "Flag", "Pin", "MergeLog", "MergedId", "MergeSnapshot"))
    other = _naming("p-other")

    report = delete_person("p-gone", _=_USER)

    after = _naming("p-gone")
    assert {t: n for t, n in after.items() if n} == {"Suppression": 2}     # kept: it keeps the record hidden
    assert _naming("p-twin") == {t: 0 for t in after}                      # the id it had absorbed, too
    assert not run_sql("SELECT FROM MergeLog WHERE keep_name = 'Jane Smith' OR dup_name = 'Jane M Smith'")
    assert not run_sql("SELECT FROM Person WHERE id = 'p-gone'")
    assert report["removed"]["Claim"] == before["Claim"] and report["removed"]["MergedId"] == 1
    assert report["removed"]["MergeLog"] == 1 and report["removed"]["MergeSnapshot"] == 1
    assert sorted(forgotten_images) == [("person", "p-gone"), ("person", "p-twin")]
    # nobody else lost anything
    assert _naming("p-other") == other
    assert run_sql("SELECT count(*) AS c FROM Claim WHERE to_id = 'co-a'")[0]["c"] == 1


def test_a_deleted_company_leaves_no_row_that_names_it(it_db, forgotten_images):
    _graph(it_db)
    before, other = _naming("co-a"), _naming("co-other")
    assert all(before[t] for t in ("Claim", "StakeHistory", "IndustryCode", "Flag", "Pin", "ScrapeRun"))

    report = delete_entity("co-a", _=_USER)

    after = _naming("co-a")
    assert {t: n for t, n in after.items() if n} == {"Suppression": 2}
    assert report["removed"]["IndustryCode"] == 1 and report["removed"]["ScrapeRun"] == 1
    assert run_sql("SELECT count(*) AS c FROM ScrapeRun WHERE id = 'run-co-a'")[0]["c"] == 1   # the log line stays
    assert forgotten_images == [("entity", "co-a")]
    assert _naming("co-other") == other
    # the people are still there, with the claims about their other companies
    assert run_sql("SELECT count(*) AS c FROM Claim WHERE from_id = 'p-other'")[0]["c"] == 1


def test_forgetting_twice_finds_nothing(it_db, forgotten_images):
    _graph(it_db)
    delete_person("p-gone", _=_USER)
    again = node_forget.forget_node("Person", "p-gone")
    assert not any(again.values())


def test_a_store_outage_does_not_stop_the_rows_going(it_db, monkeypatch):
    _graph(it_db)

    def down(kind, node_id):
        raise RuntimeError("bucket unreachable")
    monkeypatch.setattr(media, "forget", down)
    delete_person("p-gone", _=_USER)
    assert _naming("p-gone")["Claim"] == 0


@pytest.mark.parametrize("gone", ["p-twin", "p-other"])
def test_either_person_of_an_undone_merge_takes_its_log_row(it_db, forgotten_images, gone):
    """After an undo both exist again and no forwarding row joins them: the log
    row of the undone merge names the one as `keep`, the other as `dup`, and
    still carries both names — it goes with whichever of the two is deleted."""
    from app.routers.persons import merge_log, undo_merge
    _graph(it_db)
    merge_person_records("p-other", "p-twin")
    undo_merge(merge_log(limit=5, _=_USER)["entries"][0]["snapshot_id"], _=_USER)
    assert run_sql("SELECT FROM Person WHERE id = 'p-twin'") and _naming(gone)["MergeLog"] == 1

    delete_person(gone, _=_USER)

    assert _naming(gone)["MergeLog"] == 0
    assert not run_sql("SELECT FROM MergeLog WHERE dup_name = 'Jane M Smith'")


# ── a name without an id ──────────────────────────────────────────────────────

def _saying(*words) -> dict[str, list[str]]:
    """Every stored row, of any type, in whose texts all the words stand:
    {type: [the row's id, its key or its two ends]}. Asks no list of columns,
    so a new one that holds a name shows here."""
    out: dict[str, list[str]] = {}
    for kind in run_sql("SELECT name, type FROM schema:types"):
        ends = ", @out.id AS from_id, @in.id AS to_id" if kind["type"] == "edge" else ""
        for row in run_sql(f"SELECT *{ends} FROM {kind['name']}"):
            if any(all(w in str(v).casefold() for w in words) for c, v in row.items() if not c.startswith("@")):
                out.setdefault(kind["name"], []).append(
                    row.get("id") or row.get("key") or f"{row.get('from_id')} -> {row.get('to_id')}")
    return {kind: sorted(rows) for kind, rows in out.items()}


def _named_by_others(it_db):
    """Jane Quincy Example, and everything other records say of her in words —
    beside a namesake, a son and a trust that are records of their own."""
    def node(label, node_id, name, **more):
        said = {"full_name" if label == "Person" else "name": name, **more}
        it_db.run_command(f"CREATE (:{label} {{id: $id, " + ", ".join(f"{k}: ${k}" for k in said) + "})", {"id": node_id, **said})

    def tie(a, kind, b, label="Entity", to="Entity", **props):
        it_db.run_command(f"MATCH (a:{label} {{id: $a}}), (b:{to} {{id: $b}}) CREATE (a)-[:{kind} {{"
                          + ", ".join(f"{k}: ${k}" for k in props) + "}]->(b)", {"a": a, "b": b, **props})

    def joint(a, b, *names, own=()):
        text = co_filers.encode([*own, *({"name": n} for n in names)])
        tie(a, "OWNS", b, stake_percent=6.0, source_id="sec-edgar", co_filers=text)
        record_claim(kind="owns", from_id=a, to_id=b, source_id="sec-edgar", stake_percent=6.0, co_filers=text)

    def group(gid, kind, filer, holds, parties: dict):
        said = voting_groups.texts(len(parties), kind, filer, "Sample Works Inc.")
        node("VotingGroup", gid, said.pop("name"), **said, kind=kind, source_id="sec-edgar", member_keys=list(parties),
             search_text=searchable(voting_groups.name_of(len(parties), kind, filer), "Sample Works Inc."))
        for member, label in parties.values():
            tie(member, "MEMBER_OF", gid, label=label, to="VotingGroup", source_id="sec-edgar")
        tie(gid, "OWNS", holds, label="VotingGroup", stake_percent=30.0, source_id="sec-edgar")
        record_claim(kind="owns", from_id=gid, to_id=holds, source_id="sec-edgar", stake_percent=30.0)

    node("Person", "p-jane", "Jane Quincy Example", aliases=["EXAMPLE JANE Q"], sec_cik="0001234567", search_text="jane quincy example")
    node("Person", "p-namesake", "Jane Example")
    node("Person", "p-son", "Jane Example Jr.", sec_cik="0007777777")
    node("Person", "p-roe", "Richard Roe")
    for eid, name in (("co-works", "Sample Works Inc."), ("co-other", "Other Works Inc."), ("co-fund", "Sample Capital LP"),
                      ("co-fund2", "Second Capital LP"), ("co-trust", "The Jane Example Family Trust")):
        node("Entity", eid, name)
    tie("p-jane", "HAS_ROLE", "co-works", label="Person", role="Director")
    tie("p-namesake", "HAS_ROLE", "co-other", label="Person", role="Director")

    joint("co-fund", "co-works", "Jane Q. Example", "Third Capital LP", own=[co_filers.own(10, 0.7)])      # its own line beside the report's
    joint("co-fund2", "co-works", "EXAMPLE JANE")
    joint("co-fund", "co-other", "Jane Example")                       # the namesake's company

    pact, filing = voting_groups.VOTING_PACT, voting_groups.JOINT_FILING
    jane, roe = ("p-jane", "Person"), ("p-roe", "Person")
    group("g-hers", filing, "Jane Q. Example", "co-works", {"0001234567|jane q example": jane, "|sample capital": ("co-fund", "Entity")})
    group("g-pact", pact, None, "co-works", {"|richard roe": roe, "|jane example": jane})
    group("g-alone", filing, "Jane Example", "co-other", {"|jane example": jane})
    group("g-family", pact, None, "co-works", {"0007777777|jane example jr": ("p-son", "Person"), "|jane example": jane,
                                               "|jane example family trust": ("co-trust", "Entity")})

    mark = dict.fromkeys(COUNTED_IN) | {"counted_in_extent": "full", "counted_in_quote": "shares Jane Example votes as trustee"}
    for holder, counted_in in (("co-fund", "p-jane"), ("co-fund2", "co-fund")):
        run_sql("UPDATE OWNS SET " + ", ".join(f"{k} = :{k}" for k in COUNTED_IN) + " WHERE @out.id = :h AND @in.id = 'co-works'",
                {**mark, "counted_in": counted_in, "h": holder})

    for n, (target, eid) in enumerate((("jane example", None), ("J. Q. E.", "p-jane"), ("Jane Example", "p-namesake"),
                                       ("Sample Works", "co-works"))):
        run_sql("INSERT INTO ScrapeRun SET id = :id, source = 'wikidata', target = :t, status = 'ok', entity_id = :e",
                {"id": f"run{n}", "t": target, "e": eid})
    for query in ("Jane Example", "sample works"):
        analytics.record_search(query, "GB", "zero")
        ondemand._record_miss(ondemand._miss_key(query, None), datetime.now(timezone.utc))


def _edge(a: str, b: str, *props) -> dict:
    [row] = run_sql(f"SELECT {', '.join(props)} FROM OWNS WHERE @out.id = :a AND @in.id = :b", {"a": a, "b": b})
    return {p: row.get(p) for p in props}


def test_a_deleted_person_is_named_by_no_other_record(it_db, forgotten_images):
    _named_by_others(it_db)
    assert set(_saying("jane", "example")) == {"Person", "Entity", "OWNS", "Claim", "VotingGroup", "ScrapeRun",
                                               "SearchDemand", "SearchWeek", "ScrapeMiss"}

    removed = delete_person("p-jane", _=_USER)["removed"]

    # what is left is about the namesake, the son and the trust
    assert _saying("jane", "example") == {
        "Person": ["p-namesake", "p-son"], "Entity": ["co-trust"], "ScrapeRun": ["run2"], "VotingGroup": ["g-family"],
        "Claim": ["co-fund -> co-other"], "OWNS": ["co-fund -> co-other"]}
    assert _saying("quincy") == {} and _saying("1234567") == {}
    assert {k: removed[k] for k in ("co_filers", "VotingGroup", "counted_in", "ScrapeRun.target", "SearchDemand", "SearchWeek",
                                    "ScrapeMiss")} == {"co_filers": 2, "VotingGroup": 4, "counted_in": 2, "ScrapeRun.target": 2,
                                                       "SearchDemand": 1, "SearchWeek": 1, "ScrapeMiss": 1}


def test_what_stays_of_the_records_that_named_them(it_db, forgotten_images):
    _named_by_others(it_db)
    delete_person("p-jane", _=_USER)

    # the other co-filers, on the holding as in its claim; none left is none stated
    rest = co_filers.encode([co_filers.own(10, 0.7), {"name": "Third Capital LP"}])
    assert _edge("co-fund", "co-works", "co_filers", "stake_percent") == {"co_filers": rest, "stake_percent": 6.0}
    assert _edge("co-fund2", "co-works", "co_filers", "stake_percent") == {"co_filers": None, "stake_percent": 6.0}
    claims = {(c["from_id"], c["to_id"]): c.get("co_filers") for c in run_sql(
        "SELECT from_id, to_id, co_filers FROM Claim WHERE from_id IN ['co-fund', 'co-fund2']")}
    assert claims == {("co-fund", "co-works"): rest, ("co-fund2", "co-works"): None,
                      ("co-fund", "co-other"): co_filers.encode([{"name": "Jane Example"}])}

    # the groups: hers without her name, the pact with the other party, the one she was alone in gone
    groups = {g["id"]: g for g in run_sql("SELECT FROM VotingGroup")}
    assert set(groups) == {"g-hers", "g-pact", "g-family"}
    hers = groups["g-hers"]
    assert (hers["name"], hers["member_keys"]) == ("Joint filing · 2 parties", ["|sample capital"])
    assert hers["description"].startswith("A holder and its affiliates, reporting one holding of Sample Works Inc.")
    assert hers["search_text"] == searchable("Joint filing · 2 parties", "Sample Works Inc.")
    assert (groups["g-pact"]["name"], groups["g-pact"]["member_keys"]) == ("Voting group · 2 parties", ["|richard roe"])
    assert groups["g-family"]["member_keys"] == ["0007777777|jane example jr", "|jane example family trust"]
    assert _naming("g-alone")["Claim"] == 0 and _naming("g-hers")["Claim"] == 1

    # shares counted in her row are counted by themselves; a mark about another holder loses its sentence
    assert set(_edge("co-fund", "co-works", *COUNTED_IN).values()) == {None}
    assert _edge("co-fund2", "co-works", "counted_in", "counted_in_extent", "counted_in_quote") == {
        "counted_in": "co-fund", "counted_in_extent": "full", "counted_in_quote": None}

    runs = {r["id"]: (r.get("target"), r.get("entity_id")) for r in run_sql("SELECT id, target, entity_id FROM ScrapeRun")}
    assert runs == {"run0": ("(deleted)", None), "run1": ("(deleted)", None), "run2": ("Jane Example", "p-namesake"),
                    "run3": ("Sample Works", "co-works")}
    assert [r["query"] for r in run_sql("SELECT query FROM SearchDemand")] == ["sample works"]


def test_a_delete_that_broke_off_is_finished_by_the_next(it_db, forgotten_images, monkeypatch):
    """The words go before the node does: it still says what to look for."""
    _named_by_others(it_db)

    def down(*_):
        raise RuntimeError("the database went away")
    with monkeypatch.context() as broken:
        broken.setattr(node_forget, "_forget_typed", down)
        with pytest.raises(RuntimeError):
            delete_person("p-jane", _=_USER)
    assert _saying("quincy")["Person"] == ["p-jane"] and "ScrapeMiss" in _saying("jane", "example")
    delete_person("p-jane", _=_USER)
    assert _saying("quincy") == {} and "ScrapeMiss" not in _saying("jane", "example")


def test_the_filing_groups_over_a_deleted_company_go_with_it(it_db, forgotten_images):
    _named_by_others(it_db)
    removed = delete_entity("co-works", _=_USER)["removed"]
    assert removed["VotingGroup"] == 3 and [g["id"] for g in run_sql("SELECT id FROM VotingGroup")] == ["g-alone"]
    assert not any(_naming(g)["Claim"] for g in ("g-hers", "g-pact", "g-family"))
    # a company's name stays where another record states it; who was a party of the groups is still there
    assert {p["id"] for p in run_sql("SELECT id FROM Person")} == {"p-jane", "p-namesake", "p-son", "p-roe"}
    assert run_sql("SELECT count(*) AS c FROM MEMBER_OF")[0]["c"] == 1


def test_shares_counted_in_a_deleted_company_s_row(it_db, forgotten_images):
    _named_by_others(it_db)
    assert delete_entity("co-fund", _=_USER)["removed"]["counted_in"] == 1
    assert set(_edge("co-fund2", "co-works", *COUNTED_IN).values()) == {None}


def test_a_name_of_one_word_is_forgotten_with_its_country(it_db, forgotten_images):
    """A missed search is kept as "name|country", and one word is a name only where it is all there is."""
    it_db.run_command("CREATE (:Person {id: 'p', full_name: 'Example'})")
    for asked in ("Example", "Example Works"):
        ondemand._record_miss(ondemand._miss_key(asked, "GB"), datetime.now(timezone.utc))
    delete_person("p", _=_USER)
    assert [r["key"] for r in run_sql("SELECT key FROM ScrapeMiss")] == [ondemand._miss_key("Example Works", "GB")]
