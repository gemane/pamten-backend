"""Two entries of one name joined by a filing (`person_proof`, findings item 276), against a real ArcadeDB:
Nelson Peltz of Trian's group at Wendy's and Nelson Peltz on Unilever's board. Only EDGAR is mocked."""
import httpx
import pytest

pytestmark = pytest.mark.integration

SAID = ("<p>Nelson Peltz is a Founding Partner of Trian Fund Management, L.P.</p>"
        "<p>Mr Peltz currently serves as Non-Executive Chairman of The Wendy\u2019s Company.</p>")
URL = "https://www.sec.gov/Archives/edgar/data/217410/000165495422007672/a3638n.htm"
USER = {"sub": "it", "role": "admin"}


@pytest.fixture
def graph(it_db, monkeypatch):
    from app.scraper import person_proof as pp
    run = it_db.run_command
    for eid, name, cik in (("ulvr", "UNILEVER PLC", "0000217410"), ("wen", "Wendy\u2019s Co", "0000030697"),
                           ("trian", "Trian Fund Management, L.P.", "0001345471"), ("ukco", "Peltz Estates Limited", None)):
        run("CREATE (:Entity {id: $i, name: $n, type: 'company', sec_cik: $c})", {"i": eid, "n": name, "c": cik})
    run("CREATE (:VotingGroup {id: 'g', name: 'Joint filing', member_keys: []})")
    run("MATCH (g:VotingGroup {id: 'g'}), (e:Entity {id: 'wen'}) CREATE (g)-[:OWNS {source_id: 'sec-edgar'}]->(e)")
    run("MATCH (g:VotingGroup {id: 'g'}), (e:Entity {id: 'trian'}) CREATE (e)-[:MEMBER_OF {source_id: 'sec-edgar'}]->(g)")
    run("CREATE (:Person {id: 'uuid-1', full_name: 'Nelson Peltz', aliases: [], source_id: 'sec-edgar'})")
    run("MATCH (p:Person {id: 'uuid-1'}), (g:VotingGroup {id: 'g'}) CREATE (p)-[:MEMBER_OF {source_id: 'sec-edgar'}]->(g)")
    run("CREATE (:Person {id: 'choff:832LX', full_name: 'Nelson Peltz', aliases: [], birth_date: '1942-06', source_id: 'ch-officers'})")
    run("MATCH (p:Person {id: 'choff:832LX'}), (e:Entity {id: 'ulvr'}) CREATE (p)-[:HAS_ROLE {role: 'Director', source_id: 'ch-officers'}]->(e)")
    edgar = {"asked": [], "lost": False, "text": SAID, "unilever names": ["Wendy"]}

    def search(params):
        edgar["asked"].append((params["q"], params["ciks"]))
        if edgar["lost"]:
            raise httpx.ReadTimeout("stalled")
        said = params["ciks"] == "0000217410" and any(n in params["q"] for n in edgar["unilever names"])
        return {"hits": {"hits": [{"_id": "0001654954-22-007672:a3638n.htm", "_source": {"form": "6-K", "file_date": "2022-05-31"}}]
                         if said else []}}
    monkeypatch.setattr(pp.sec_client, "search", search)
    monkeypatch.setattr(pp.sec_client, "_get_text", lambda url: edgar["text"])
    it_db.edgar = edgar
    return it_db


def _people(db):
    return sorted(r["id"] for r in db.run_sql("SELECT id FROM Person"))


def test_a_filing_joins_the_two_and_the_log_keeps_it(graph):
    from app import person_identity, suppressions
    from app.database import db
    from app.routers.persons import merge_log, undo_merge
    from app.scraper.person_proof import REASON, join_proved_persons
    out = join_proved_persons()
    assert (out["asked"], out["lost"], out["left"]) == (1, 0, 0)
    [proof] = out["proved"]
    assert (proof["url"], proof["form"], proof["filed"]) == (URL, "6-K", "2022-05-31")
    [left] = _people(graph)
    assert proof["keep_id"] == left
    ties = graph.run_command("MATCH (p:Person)-[:HAS_ROLE]->(e:Entity) RETURN e.id AS e"), graph.run_command(
        "MATCH (p:Person)-[:MEMBER_OF]->(g:VotingGroup) RETURN g.id AS g")
    assert ties == ([{"e": "ulvr"}], [{"g": "g"}])
    [entry] = merge_log(limit=10, _=USER)["entries"]
    assert (entry["reason"], entry["evidence_url"]) == (REASON, URL)
    with db.get_session() as session:
        merged = person_identity.identity(session, {"id": left}, suppressions.Guard(set(), set()))["merged"]
    assert merged["tier"] == "strong" and [(e["basis"], e["evidence_url"]) for e in merged["entries"]] == [("filing", URL)]
    # … and the undo takes them apart, for good
    undo_merge(entry["snapshot_id"], _=USER)
    assert len(_people(graph)) == 2
    assert join_proved_persons()["asked"] == 0
    from app.db.schema import undeclared_properties
    assert undeclared_properties() == {}


def test_a_dry_run_asks_and_changes_nothing(graph):
    from app.scraper.person_proof import join_proved_persons
    assert len(join_proved_persons(apply=False)["proved"]) == 1 and len(_people(graph)) == 2
    assert graph.run_sql("SELECT count(*) AS n FROM MergeLog")[0]["n"] == 0


def test_the_issuer_of_the_group_and_its_other_parties_are_asked_about(graph):
    """He has no line of his own to Wendy's: the group holds the shares."""
    from app.scraper.person_proof import prove
    graph.edgar["text"] = "<p>nothing about him</p>"
    a, b = ({"id": i, "full_name": "Nelson Peltz"} for i in ("uuid-1", "choff:832LX"))
    assert prove(a, b) is None
    assert set(graph.edgar["asked"]) == {('"Peltz" "UNILEVER"', "0000030697"), ('"Peltz" "UNILEVER"', "0001345471"),
                                         ('"Peltz" "Wendy\'s"', "0000217410"), ('"Peltz" "Trian Fund Management"', "0000217410")}


def test_a_search_lost_to_the_network_is_counted_and_joins_nobody(graph):
    from app.scraper.person_proof import join_proved_persons
    graph.edgar["lost"] = True
    out = join_proved_persons()
    assert (out["asked"], out["lost"], out["proved"]) == (1, 1, []) and len(_people(graph)) == 2


def test_a_company_in_common_is_the_checks_affair(graph):
    from app.scraper.person_proof import join_proved_persons
    graph.run_command("MATCH (p:Person {id: 'choff:832LX'}), (e:Entity {id: 'wen'}) CREATE (p)-[:HAS_ROLE {role: 'Director'}]->(e)")
    assert join_proved_persons()["proved"] == [] and graph.edgar["asked"] == []


def _wikidatas(db, company, name="Nelson Peltz"):
    db.run_command("CREATE (:Person {id: 'wd:Q6990685', full_name: $n, search_text: $n, aliases: [], wikidata_id: 'Q6990685', "
                   "source_id: 'wikidata'})", {"n": name})
    db.run_command("MATCH (p:Person {id: 'wd:Q6990685'}), (e:Entity {id: $e}) CREATE (p)-[:HAS_ROLE {role: 'Director', "
                   "source_id: 'wikidata'}]->(e)", {"e": company})


def test_a_third_entry_meets_the_one_that_is_left(graph, monkeypatch):
    """The first pair merges Unilever's entry away; the pair that names it next goes on from where it lives now."""
    from app.scraper import person_proof as pp
    graph.run_command("CREATE (:Entity {id: 'msg', name: 'Madison Square Garden Sports Corp.', type: 'company'})")
    _wikidatas(graph, "msg")
    graph.edgar["unilever names"] = ["Wendy", "Madison"]
    graph.edgar["text"] = SAID.replace("Company.</p>", "Company and on the Boards of Janus Henderson Group Plc and Madison "
                                                       "Square Garden Sports Corp.</p>")
    entry = {i: {"id": i, "full_name": "Nelson Peltz", "wikidata_id": "Q6990685" if i.startswith("wd:") else None}
             for i in ("uuid-1", "choff:832LX", "wd:Q6990685")}
    monkeypatch.setattr(pp, "pairs_to_ask", lambda groups: [
        (entry["uuid-1"], entry["choff:832LX"]), (entry["wd:Q6990685"], entry["choff:832LX"]), (entry["uuid-1"], entry["wd:Q6990685"])])
    out = pp.join_proved_persons()
    assert out["asked"] == 2 and len(out["proved"]) == 2                        # the third pair is one entry by then
    assert _people(graph) == ["wd:Q6990685"]                                    # Wikidata's is kept, as the check keeps it


def test_the_check_looks_at_the_joined_ones_again(graph):
    """Wikidata's entry has a seat at Unilever: the check joins it with whoever has the officer's."""
    from app.scraper.person_proof import join_proved_persons
    _wikidatas(graph, "ulvr", "Nelson P. Peltz")
    out = join_proved_persons()
    assert len(out["proved"]) >= 1 and len(_people(graph)) == 1


def test_the_limit_leaves_the_rest_for_the_next_run(graph):
    from app.scraper.person_proof import join_proved_persons
    out = join_proved_persons(max_pairs=0)
    assert (out["asked"], out["left"]) == (0, 1) and graph.edgar["asked"] == []
