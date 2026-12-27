"""Exhibit 21 write path against a real ArcadeDB: record → runner → database →
read the fields back. The mapper proving a field means nothing about storage
(the PSC register_id lesson), so this drives run_sec_ex21 end to end with only
the network mocked."""
import pytest
from unittest.mock import patch

from app.config import settings
from app.scraper import runner_sec_filings

pytestmark = pytest.mark.integration

APPLE_DATA = {
    "subsidiaries": [
        {"name": "Apple Operations International Limited", "jurisdiction": "Ireland"},
        {"name": "Braeburn Capital, Inc.", "jurisdiction": "Nevada, U.S.",
         "stake_percent": 100.0},
        {"name": "Diagnosys (Pinpoint) Inc.", "jurisdiction": "Florida, USA"},
        {"name": "Apple Ruritania GmbH", "jurisdiction": "Ruritania"},  # unmappable
    ],
    "form": "10-K", "filing_date": "2025-10-31",
    "url": "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/a10-kexhibit21109272025.htm",
}


@pytest.fixture(autouse=True)
def _flags():
    with patch.object(settings, "SCRAPER_ENABLED", True), \
         patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch("app.scraper.sec_filer.fetch_filer_identity", return_value=(None, None)):   # no network
        yield


def _apple(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'apple', name: 'Apple Inc.', name_normalized: 'apple', "
        "search_text: 'Apple Inc.', type: 'company', sec_cik: '0000320193'})")


def test_writes_subsidiaries_with_provenance_and_reads_them_back(it_db):
    _apple(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=APPLE_DATA):
        result = runner_sec_filings.run_sec_ex21("Apple")
    assert result["status"] == "ok"
    assert result["total"] == 4
    assert result["unmapped_jurisdictions"] == 1

    rows = it_db.run_command(
        "MATCH (a:Entity {id:'apple'})-[r:OWNS]->(b:Entity) "
        "RETURN b.name AS name, b.country AS country, r.filing_type AS ft, "
        "r.ownership_type AS ot, r.since AS since, r.source_date AS asof, "
        "r.source_url AS url, r.stake_percent AS stake")
    got = {dict(r)["name"]: dict(r) for r in rows}
    assert set(got) == {"Apple Operations International Limited",
                        "Braeburn Capital, Inc.", "Apple Ruritania GmbH",
                        "Diagnosys (Pinpoint) Inc."}
    ie = got["Apple Operations International Limited"]
    assert ie["country"] == "IE"
    assert ie["ft"] == "EX-21"
    assert ie["ot"] == "controlling"
    # A subsidiary LIST says what is held as of the filing, not since when:
    # the date is the as-of/source date and no start date is invented.
    assert ie["since"] is None
    assert ie["asof"] == "2025-10-31"
    assert "a10-kexhibit21" in ie["url"]
    assert ie["stake"] is None, "the exhibit states no stake; none is invented"
    assert got["Braeburn Capital, Inc."]["country"] == "US"
    # The finer grain the filing stated must survive — the reported bug.
    juris = it_db.run_command(
        "MATCH (:Entity {id:'apple'})-[:OWNS]->(b:Entity {name:'Diagnosys (Pinpoint) Inc.'}) "
        "RETURN b.country AS country, b.jurisdiction_code AS jc")
    assert dict(juris[0])["country"] == "US"
    assert dict(juris[0])["jc"] == "US-FL", "Florida, not just United States"
    assert got["Braeburn Capital, Inc."]["stake"] == 100.0, \
        "a STATED percentage (Astronics-style column) is stored"
    assert got["Apple Ruritania GmbH"]["country"] is None, \
        "unmappable jurisdiction stays uncoded, never guessed"


def test_resolves_an_existing_node_instead_of_duplicating(it_db):
    _apple(it_db)
    # the Irish subsidiary already exists from a GLEIF import, with an LEI
    it_db.run_command(
        "CREATE (:Entity {id: 'lei:APPLEOPS00000000001X', "
        "name: 'Apple Operations International Limited', "
        "name_normalized: 'apple operations international', "
        "search_text: 'Apple Operations International Limited', type: 'company', "
        "lei_id: 'APPLEOPS00000000001X'})")
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=APPLE_DATA):
        runner_sec_filings.run_sec_ex21("Apple")
    # count on `name`, not search_text: the FULL_TEXT index makes equality on
    # search_text behave as a token match ('Apple' matched three rows here)
    n = it_db.run_sql("SELECT count(*) AS n FROM Entity "
                      "WHERE name = 'Apple Operations International Limited'")[0]["n"]
    assert n == 1, "resolved by name — no duplicate beside the GLEIF node"
    edge = it_db.run_command(
        "MATCH (a:Entity {id:'apple'})-[:OWNS]->(b:Entity {id:'lei:APPLEOPS00000000001X'}) "
        "RETURN count(*) AS n")
    assert dict(edge[0])["n"] == 1, "the edge points at the existing node"


def test_rerun_is_gated_and_idempotent(it_db):
    _apple(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=APPLE_DATA):
        first = runner_sec_filings.run_sec_ex21("Apple")
        second = runner_sec_filings.run_sec_ex21("Apple")
        forced = runner_sec_filings.run_sec_ex21("Apple", force=True)
    assert first["status"] == "ok"
    assert second["status"] == "fresh", "same filing → gated"
    assert forced["status"] == "ok"
    n = it_db.run_command("MATCH (:Entity {id:'apple'})-[r:OWNS]->() RETURN count(r) AS n")
    assert dict(n[0])["n"] == 4, "force re-run updates, never doubles edges"


def test_the_filers_own_row_is_not_its_subsidiary(it_db):
    # NYT's list opens with "The New York Times Company" (EDGAR: "NEW YORK
    # TIMES CO"); the 2026-10-29b rebuild wrote it as a copy of the filer with
    # nine subsidiaries under it. A reader that keeps the row must not.
    # the aliases bag (Wikidata's and EDGAR's former names merged) is NOT the
    # filer's names (findings item 58); the dated former names of its own CIK are
    it_db.run_command(
        "CREATE (:Entity {id: 'sec:0000071691', name: 'New York Times Co', "
        "name_normalized: 'new york times', search_text: 'New York Times Co', "
        "type: 'company', sec_cik: '0000071691', aliases: ['NYT', 'NYT Capital, LLC'], "
        "other_names: ['NEW YORK TIMES CO'], former_names: ['New York Times Co Inc|1990-01-01'], "
        "country: 'US'})")
    data = {"subsidiaries": [
        {"name": "The New York Times Company", "jurisdiction": "New York"},
        {"name": "NYT Capital, LLC", "jurisdiction": "Delaware", "parent_basis": "indent"},
        {"name": "The New York Times Company Pty Limited", "jurisdiction": "Australia"},
        # a namesake registered elsewhere is a subsidiary, not the filer
        {"name": "The New York Times Company", "jurisdiction": "Japan"}],
        "form": "10-K", "filing_date": "2026-02-25",
        "url": "https://www.sec.gov/Archives/edgar/data/71691/000007169126000010/nyt-20251228xex21.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data) as fetch, \
         patch("app.scraper.sec_filer.fetch_filer_identity", return_value=("NEW YORK TIMES CO", "US-NY")):
        result = runner_sec_filings.run_sec_ex21("New York Times Co")
    assert result["status"] == "ok"
    # every name the filer goes by ITSELF reaches the parser — not its aliases
    assert fetch.call_args.kwargs["registrant"] == [
        "New York Times Co", "NEW YORK TIMES CO", "New York Times Co Inc"]
    assert fetch.call_args.kwargs["home"] == "US-NY"
    rows = it_db.run_command("MATCH (:Entity {id:'sec:0000071691'})-[:OWNS]->(b:Entity) "
                             "RETURN b.name AS name, b.country AS country")
    assert sorted((dict(r)["name"], dict(r)["country"]) for r in rows) == [
        ("NYT Capital, LLC", "US"), ("The New York Times Company", "JP"),
        ("The New York Times Company Pty Limited", "AU")]
    n = it_db.run_sql("SELECT count(*) AS n FROM Entity WHERE name = 'The New York Times Company' "
                      "AND (country IS NULL OR country = 'US')")[0]["n"]
    assert n == 0, "no copy of the filer"


def test_a_wikidata_alias_naming_another_company_does_not_drop_its_row(it_db):
    # Findings item 58: Wikidata lists "T. Rowe Price Associates, Inc." (the
    # adviser, CIK 80255) as an alias of the Group's item. With the aliases bag
    # among the filer's names the adviser's row read as the filer's own: both
    # rebuilds wrote 34 of the list's 35 rows. EDGAR names the Group surname
    # first, "PRICE T ROWE GROUP INC" — the Group's own row is still dropped.
    it_db.run_command(
        "CREATE (:Entity {id: 'sec:0001113169', name: 'T. Rowe Price Group, Inc.', "
        "name_normalized: 't rowe price group', search_text: 'T. Rowe Price Group, Inc.', "
        "type: 'company', sec_cik: '0001113169', "
        "aliases: ['T. Rowe Price Associates, Inc.', 'T. Rowe Price'], country: 'US'})")
    data = {"subsidiaries": [
        {"name": "T. Rowe Price Group, Inc.", "jurisdiction": "Maryland"},
        {"name": "T. Rowe Price Associates, Inc.", "jurisdiction": "Maryland"},
        {"name": "T. Rowe Price Investment Services, Inc.", "jurisdiction": "Maryland"}],
        "form": "10-K", "filing_date": "2026-02-13",
        "url": "https://www.sec.gov/Archives/edgar/data/1113169/000111316926000013/trow-20251231xex21.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data) as fetch, \
         patch("app.scraper.sec_filer.fetch_filer_identity", return_value=("PRICE T ROWE GROUP INC", "US-MD")):
        result = runner_sec_filings.run_sec_ex21("T. Rowe Price Group")
    assert result["status"] == "ok"
    assert fetch.call_args.kwargs["registrant"] == ["T. Rowe Price Group, Inc.", "PRICE T ROWE GROUP INC"]
    rows = it_db.run_command("MATCH (:Entity {id:'sec:0001113169'})-[:OWNS]->(b:Entity) RETURN b.name AS name")
    assert sorted(dict(r)["name"] for r in rows) == [
        "T. Rowe Price Associates, Inc.", "T. Rowe Price Investment Services, Inc."]
    n = it_db.run_sql("SELECT count(*) AS n FROM Entity WHERE name = 'T. Rowe Price Group, Inc.'")[0]["n"]
    assert n == 1, "no copy of the filer under its natural-order name"


def test_no_cik_asks_for_the_sec_scrape_first(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'nocik', name: 'Private GmbH', name_normalized: 'private', "
        "search_text: 'Private GmbH', type: 'company'})")
    result = runner_sec_filings.run_sec_ex21("Private GmbH")
    assert result["status"] == "needs_sec_scrape"
    n = it_db.run_command("MATCH ()-[r:OWNS]->() RETURN count(r) AS n")
    assert dict(n[0])["n"] == 0, "nothing written before the record is judged"


# ── Co-holders a percentage cell names ────────────────────────────────────────

CHUBB_DATA = {
    "subsidiaries": [
        {"name": "Chubb Tempest Reinsurance Ltd.", "jurisdiction": "Bermuda", "stake_percent": 100.0},
        {"name": "Chubb Bermuda Insurance Ltd.", "jurisdiction": "Bermuda", "stake_percent": 100.0},
        # "66.66% 33.33% (Chubb Bermuda Insurance Ltd.)"
        {"name": "Oasis Investments Ltd.", "jurisdiction": "Bermuda", "stake_percent": 66.66,
         "co_owners": [{"name": "Chubb Bermuda Insurance Ltd.", "stake_percent": 33.33}]},
        # "87.99% 12.01% (Chubb Limited)" — the co-holder is the filer itself
        {"name": "Chubb INA Holdings LLC", "jurisdiction": "USA (Delaware)", "stake_percent": 87.99,
         "co_owners": [{"name": "Chubb Limited", "stake_percent": 12.01}]},
        # a co-holder the list does not carry: no edge, nothing looked up
        {"name": "Chubb Seguros Chile S.A.", "jurisdiction": "Chile", "stake_percent": 99.0,
         "co_owners": [{"name": "Some Stranger Holdings", "stake_percent": 1.0}]},
        # the nominal second shareholder Mexican law requires
        {"name": "AFIA Finance Corporation", "jurisdiction": "USA (Delaware)", "stake_percent": 100.0},
        {"name": "Chubb Seguros México S.A.", "jurisdiction": "Mexico", "stake_percent": 99.9999996,
         "co_owners": [{"name": "AFIA Finance Corporation", "stake_percent": 0.0000003}]},
    ],
    "form": "10-K", "filing_date": "2026-02-26",
    "url": "https://www.sec.gov/Archives/edgar/data/896159/000089615926000012/cb-20251231xex211.htm",
}


def test_co_holders_get_their_own_edges_and_the_filer_its_own_share(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'chubb', name: 'CHUBB LIMITED', name_normalized: 'chubb', "
        "search_text: 'CHUBB LIMITED', type: 'company', sec_cik: '0000896159'})")
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=CHUBB_DATA):
        result = runner_sec_filings.run_sec_ex21("Chubb")
    assert result["status"] == "ok"
    assert result["total"] == 7 and result["co_owner_edges"] == 2

    def read():
        rows = it_db.run_command(
            "MATCH (a:Entity)-[r:OWNS]->(b:Entity) RETURN a.name AS owner, b.name AS owned, "
            "r.stake_percent AS stake, r.filing_type AS ft, r.ownership_type AS ot")
        return {(r["owner"], r["owned"]): (r.get("stake"), r.get("ft")) for r in rows}, \
               {(r["owner"], r["owned"]): r.get("ot") for r in rows}
    edges, types = read()
    # the listed holding at its stated share…
    assert edges[("CHUBB LIMITED", "Oasis Investments Ltd.")] == (66.66, "EX-21")
    # …and the co-holder's edge, from the listed subsidiary, at its share
    assert edges[("Chubb Bermuda Insurance Ltd.", "Oasis Investments Ltd.")] == (33.33, "EX-21")
    # a co-holder that is the filer becomes the filer's own stake
    assert edges[("CHUBB LIMITED", "Chubb INA Holdings LLC")][0] == 12.01
    # an unlisted co-holder draws nothing and creates nobody
    assert not any(o == "Some Stranger Holdings" for o, _ in edges)
    assert it_db.run_command("MATCH (e:Entity) WHERE e.name CONTAINS 'Stranger' RETURN count(e) AS n")[0]["n"] == 0
    assert len(edges) == 9
    # a co-holder is typed by its share, not "controlling" like a listed subsidiary
    assert types[("AFIA Finance Corporation", "Chubb Seguros México S.A.")] == "minority"
    assert types[("Chubb Bermuda Insurance Ltd.", "Oasis Investments Ltd.")] == "controlling"   # 33.33%
    assert types[("CHUBB LIMITED", "Chubb Seguros México S.A.")] == "controlling"
    # a re-read corrects the type on the existing edge, not only the stake
    it_db.run_command("MATCH ()-[r:OWNS]->(:Entity {name: 'Chubb Seguros México S.A.'}) "
                      "SET r.ownership_type = 'controlling'")
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=CHUBB_DATA):
        runner_sec_filings.run_sec_ex21("Chubb", force=True)
    assert read()[1][("AFIA Finance Corporation", "Chubb Seguros México S.A.")] == "minority"


# Under a nested parent, a cell whose first share names its own holder
# (findings item 100): Chubb's Colombia row "46.3425521% (Vigilant …) … 17.0140717%
# (Chubb INA International Holdings Ltd.)" gave the tree parent Vigilant's share
# AND left out its own (Colombia 129 %); Chile's parent got its Chilean branch's
# 98.97 % beside the branch (199 %).
CIIH = "Chubb INA International Holdings Ltd."
NESTED = {
    "subsidiaries": [
        {"name": CIIH, "jurisdiction": "Bermuda", "stake_percent": 100.0},
        {"name": "Vigilant Insurance Company", "jurisdiction": "USA (New York)", "stake_percent": 100.0},
        {"name": CIIH + ", Agencia en Chile", "jurisdiction": "Chile", "stake_percent": 100.0},
        {"name": "Chubb Seguros Colombia S.A.", "jurisdiction": "Colombia", "parent": CIIH, "parent_basis": "indent",
         "co_owners": [{"name": "Vigilant Insurance Company", "stake_percent": 46.3425521},
                       {"name": CIIH, "stake_percent": 17.0140717}]},
        {"name": "Chubb Seguros Chile S.A.", "jurisdiction": "Chile", "parent": CIIH, "parent_basis": "indent",
         "co_owners": [{"name": CIIH + ", Agencia en Chile", "stake_percent": 98.974628}]},
        # the filer writes "Holding" here, its parent row "Holdings"
        {"name": "PT Chubb Life Insurance Indonesia", "jurisdiction": "Indonesia", "parent": CIIH,
         "parent_basis": "indent",
         "co_owners": [{"name": "Chubb INA International Holding Ltd.", "stake_percent": 59.35}]},
    ],
    "form": "10-K", "filing_date": "2026-02-26",
    "url": "https://www.sec.gov/Archives/edgar/data/896159/000089615926000005/cb-12312025xex211.htm",
}


def test_a_nested_parent_named_among_the_co_holders_gets_its_named_share(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'chubb', name: 'CHUBB LIMITED', name_normalized: 'chubb', "
        "search_text: 'CHUBB LIMITED', type: 'company', sec_cik: '0000896159'})")
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=NESTED):
        assert runner_sec_filings.run_sec_ex21("Chubb")["status"] == "ok"
    rows = it_db.run_command("MATCH (a:Entity)-[r:OWNS]->(b:Entity) RETURN a.name AS owner, "
                             "b.name AS owned, r.stake_percent AS stake")
    edges = {(r["owner"], r["owned"]): r.get("stake") for r in rows}
    assert edges[(CIIH, "Chubb Seguros Colombia S.A.")] == 17.0140717
    assert edges[("Vigilant Insurance Company", "Chubb Seguros Colombia S.A.")] == 46.3425521
    # the branch holds Chile; the tree parent is drawn, with no share of its own stated
    assert edges[(CIIH + ", Agencia en Chile", "Chubb Seguros Chile S.A.")] == 98.974628
    assert edges[(CIIH, "Chubb Seguros Chile S.A.")] is None
    assert edges[(CIIH, "PT Chubb Life Insurance Indonesia")] == 59.35
    assert not any(o == "Chubb INA International Holding Ltd." for o, _ in edges)


# ── The tree the filer draws ──────────────────────────────────────────────────

def _tree_data(**over):
    return {**{
        "subsidiaries": [
            {"name": "Aquarion Company", "jurisdiction": "Delaware", "parent_basis": "indent",
             "read_from": "table"},
            {"name": "Aquarion Water Company", "jurisdiction": "Connecticut",
             "parent": "Aquarion Company", "parent_basis": "indent", "read_from": "table"},
            {"name": "Abenaki Water Co., Inc.", "jurisdiction": "New Hampshire",
             "parent": "Aquarion Water Company", "parent_basis": "indent", "stake_percent": 100.0,
             "read_from": "table"},
            {"name": "HWP Company", "jurisdiction": "Massachusetts", "parent_basis": "indent",
             "read_from": "table"},
            # a parent the list does not carry: stays under the filer, counted
            {"name": "Orphan Holdings LLC", "jurisdiction": "Delaware",
             "parent": "Yahoo! Inc.", "parent_basis": "heading", "read_from": "table"},
        ],
        "form": "10-K", "filing_date": "2026-02-17",
        "url": "https://www.sec.gov/Archives/edgar/data/72741/000007274126000010/a2025-ex21.htm",
    }, **over}


def _eversource(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'es', name: 'Eversource Energy', name_normalized: 'eversource energy', "
        "search_text: 'Eversource Energy', type: 'company', sec_cik: '0000072741'})")


def _owns(it_db):
    rows = it_db.run_command(
        "MATCH (a:Entity)-[r:OWNS]->(b:Entity) WHERE r.until IS NULL RETURN a.id AS o, b.name AS s, "
        "r.direct_or_indirect AS doi, r.structure_basis AS sb, r.source_id AS src, r.stake_percent AS stake, "
        "r.read_from AS rf")
    return {(r["o"], r["s"]): (r.get("doi"), r.get("sb"), r.get("src"), r.get("stake"), r.get("rf"))
            for r in rows}


def test_a_drawn_tree_puts_each_subsidiary_under_its_parent_not_the_filer(it_db):
    _eversource(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=_tree_data()):
        result = runner_sec_filings.run_sec_ex21("Eversource")
    assert result["status"] == "ok"
    assert (result["total"], result["nested"], result["unresolved_parents"], result["detached"]) == (5, 2, 1, 0)
    edges = _owns(it_db)
    aq = it_db.run_command("MATCH (e:Entity {name: 'Aquarion Company'}) RETURN e.id AS id")[0]["id"]
    aw = it_db.run_command("MATCH (e:Entity {name: 'Aquarion Water Company'}) RETURN e.id AS id")[0]["id"]
    assert edges[("es", "Aquarion Company")][:2] == ("direct", "ex21_indent")
    assert edges[(aq, "Aquarion Water Company")][:2] == ("direct", "ex21_indent")
    assert edges[(aw, "Abenaki Water Co., Inc.")] [:2] == ("direct", "ex21_indent")
    assert edges[(aw, "Abenaki Water Co., Inc.")][3] == 100.0      # the row's stake is the parent's
    assert ("es", "Aquarion Water Company") not in edges           # NOT also under the filer
    assert ("es", "Abenaki Water Co., Inc.") not in edges
    assert edges[("es", "Orphan Holdings LLC")][:2] == (None, None)   # unresolved parent: flat, unmarked
    assert edges[("es", "HWP Company")][:2] == ("direct", "ex21_indent")
    # How surely each edge was read: the rows are table cells, but a place in
    # the tree drawn by indentation makes the edge a `layout` reading; the
    # orphan's place was not used, so its edge is the row's own grade.
    assert edges[(aw, "Abenaki Water Co., Inc.")][4] == "layout"
    assert edges[("es", "HWP Company")][4] == "layout"
    assert edges[("es", "Orphan Holdings LLC")][4] == "table"
    claims = it_db.run_command(
        "MATCH (c:Claim {kind: 'owns'}) RETURN c.to_id AS to, c.read_from AS rf")
    abenaki = it_db.run_command("MATCH (e:Entity {name: 'Abenaki Water Co., Inc.'}) RETURN e.id AS id")[0]["id"]
    assert {r["to"]: r["rf"] for r in claims}[abenaki] == "layout", "the claim carries the grade too"


def test_a_re_read_that_finds_the_tree_withdraws_the_flat_filer_edges(it_db):
    _eversource(it_db)
    flat = _tree_data(subsidiaries=[{k: v for k, v in s.items() if k not in ("parent", "parent_basis")}
                                    for s in _tree_data()["subsidiaries"]])
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=flat):
        runner_sec_filings.run_sec_ex21("Eversource")
    assert ("es", "Abenaki Water Co., Inc.") in _owns(it_db)
    # GLEIF also states the filer's ultimate-parent link to one of them — on
    # the pair's one shared edge, as the delta writes it
    from app.scraper.gleif_incremental import _owns_edge_upsert
    aw = it_db.run_command("MATCH (e:Entity {name: 'Aquarion Water Company'}) RETURN e.id AS id")[0]["id"]
    assert _owns_edge_upsert("es", aw, "LEI0000000000000AW00", "indirect", "gleif", 92, None) == "adopted"
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=_tree_data()):
        result = runner_sec_filings.run_sec_ex21("Eversource", force=True)
    assert result["detached"] == 2
    edges = _owns(it_db)
    assert ("es", "Abenaki Water Co., Inc.") not in edges           # SEC's alone: deleted
    # GLEIF's link stays, and no longer cites SEC for anything
    assert edges[("es", "Aquarion Water Company")][:4] == ("indirect", None, "gleif", None)
    claims = {r["source_id"] for r in it_db.run_sql(
        "SELECT source_id FROM Claim WHERE from_id = 'es' AND to_id IN "
        "(SELECT id FROM Entity WHERE name IN ['Aquarion Water Company', 'Abenaki Water Co., Inc.'])")}
    assert claims == {"gleif"}


def test_the_history_walks_the_tree(it_db):
    from app.scraper.mapper import normalize_entity_name as n
    _eversource(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=_tree_data()):
        runner_sec_filings.run_sec_ex21("Eversource")
    history = [{"as_of": "2025-12-31", "filing_date": "2026-02-17", "form": "10-K",
                "url": "https://www.sec.gov/2026.htm",
                "names": {n("Aquarion Company"), n("Aquarion Water Company"), n("Abenaki Water Co., Inc.")}},
               {"as_of": "2019-12-31", "filing_date": "2020-02-17", "form": "10-K",
                "url": "https://www.sec.gov/2020.htm",
                "names": {n("Aquarion Company"), n("Aquarion Water Company"), n("Abenaki Water Co., Inc.")}}]
    with patch("app.name_search.resolve_best_entity", return_value={"id": "es", "sec_cik": "0000072741"}), \
         patch("app.scraper.sec_ex21.fetch_subsidiary_history", return_value=history):
        res = runner_sec_filings.run_sec_ex21_history("Eversource")
    assert res["status"] == "ok" and res["total"] == 3
    since = {r["s"]: r["since"] for r in it_db.run_command(
        "MATCH (a:Entity)-[r:OWNS]->(b:Entity) WHERE r.until IS NULL RETURN b.name AS s, r.since AS since")}
    # the nested edges (holder → subsidiary) are dated, not only the filer's
    assert since["Aquarion Water Company"] == "2019-12-31"
    assert since["Abenaki Water Co., Inc."] == "2019-12-31"


def _abinbev(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'abi', name: 'Anheuser-Busch InBev SA/NV', name_normalized: 'anheuser busch inbev', "
        "search_text: 'Anheuser-Busch InBev', type: 'company', sec_cik: '0001668717'})")


def test_abinbevs_list_from_its_20f_note_lands_with_stakes(it_db):
    # the list read from note 34 of the 20-F (no Exhibit 8.1 file): stakes,
    # countries from the country rows, the note as the source
    from pathlib import Path
    from app.scraper.sec_ex21 import parse_exhibit
    note = (Path(__file__).parents[1] / "scraper" / "fixtures" / "abinbev_20f_note34.htm").read_text()
    data = {"subsidiaries": parse_exhibit(note, "Anheuser-Busch InBev SA/NV"), "form": "20-F",
            "filing_date": "2026-03-03",
            "url": "https://www.sec.gov/Archives/edgar/data/1668717/000119312526088105/d65314d20f.htm#note-34"}
    _abinbev(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        result = runner_sec_filings.run_sec_ex21("Anheuser-Busch InBev")
    assert result["status"] == "ok" and result["total"] == 65
    row = it_db.run_command(
        "MATCH (:Entity {id:'abi'})-[r:OWNS]->(b:Entity {name: 'Cerveceria y Malteria Quilmes Saica Y G'}) "
        "RETURN b.country AS country, r.stake_percent AS stake, r.filing_type AS ft, r.source_url AS url")
    assert row == [{"country": "AR", "stake": 61.63, "ft": "EX-8.1", "url": data["url"]}]


@pytest.mark.parametrize("filings,status", [([], "no_annual_filing"),
                                            ([("10-K", "0000000001-26-000001", "2026-02-25", "")], "no_exhibit")])
def test_no_list_says_why(it_db, filings, status):
    # SoftBank, Vanguard, FMR file no 10-K/20-F at all — "no exhibit" said the
    # filing lacked one
    _apple(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=None), \
         patch("app.scraper.sec_ex21.annual_filings", return_value=filings):
        assert runner_sec_filings.run_sec_ex21("Apple")["status"] == status


def test_a_list_from_an_earlier_f1_is_dated_by_it_and_confirmed_by_the_20f(it_db):
    # "8.1 Subsidiaries (incorporated by reference to Exhibit 21.1 to our Form
    # F-1 filed on May 2, 2025)" — the list describes the group as it was then
    data = {"subsidiaries": [{"name": "Kandal Sub Pte. Ltd.", "jurisdiction": "Singapore"}],
            "form": "F-1", "filing_date": "2025-05-02", "exhibit": "21",
            "url": "https://www.sec.gov/Archives/edgar/data/1/000000000125000002/ex21-1.htm",
            "confirmed_by": "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/x20f.htm",
            "confirmed_on": "2026-04-30"}
    _apple(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        result = runner_sec_filings.run_sec_ex21("Apple")
    assert result["status"] == "ok" and result["confirmed_on"] == "2026-04-30"
    assert result["confirmed_by"].endswith("x20f.htm") and result["source_url"].endswith("ex21-1.htm")
    row = it_db.run_command(
        "MATCH (:Entity {id:'apple'})-[r:OWNS]->(b:Entity {name: 'Kandal Sub Pte. Ltd.'}) "
        "RETURN r.filing_type AS ft, r.source_date AS asof, r.source_url AS url")
    assert row == [{"ft": "EX-21", "asof": "2025-05-02", "url": data["url"]}]
    # record_run keeps a finished run's note in `error` (run_log._safe_finish)
    note = it_db.run_command("MATCH (r:ScrapeRun {source: 'sec-ex21'}) RETURN r.error AS note")
    assert "re-affirmed by the 20-F of 2026-04-30" in (note[0]["note"] or "")


def test_the_places_land_as_countries_and_mauritius_is_not_us(it_db):
    # "Mauritius", "Cyprus" and "Belarus" mapped to the US until the US-suffix
    # rule got its word boundary
    from app.scraper.sec_ex21 import parse_exhibit
    rows = "".join(f"<tr><td>{n}</td><td>{p}</td></tr>" for n, p in (
        ("Cartrack Inc.", "USA"), ("Borr (Mauritius) Holdings Limited", "Mauritius"),
        ("Alpha Cyprus Ltd", "Cyprus"), ("Beta Belarus LLC", "Belarus")))
    subs = parse_exhibit(f"<table><tr><td>Name</td><td>Jurisdiction</td></tr>{rows}</table>")
    data = {"subsidiaries": subs, "form": "20-F", "filing_date": "2026-06-30",
            "url": "https://www.sec.gov/Archives/edgar/data/1/000000000126000009/ex8-1.htm"}
    _apple(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        result = runner_sec_filings.run_sec_ex21("Apple")
    assert result["status"] == "ok" and result["total"] == 4
    assert result["unmapped_jurisdictions"] == 0
    got = {r["name"]: r["country"] for r in it_db.run_command(
        "MATCH (:Entity {id:'apple'})-[r:OWNS]->(b:Entity) RETURN b.name AS name, b.country AS country")}
    assert got == {"Cartrack Inc.": "US", "Borr (Mauritius) Holdings Limited": "MU",
                   "Alpha Cyprus Ltd": "CY", "Beta Belarus LLC": "BY"}


def _exito(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'exito', name: 'Almacenes Exito S.A.', name_normalized: 'almacenes exito', "
        "search_text: 'Almacenes Exito S.A.', type: 'company', sec_cik: '0001957146'})")


def test_a_parent_column_puts_the_stake_on_the_parents_edge(it_db):
    # Almacenes Éxito: "Direct controlling entity" + that entity's stake. The
    # 80% is Viva Malls', never the filer's; a parent the list does not carry
    # leaves the row under the filer WITHOUT the stake
    from app.scraper.sec_ex21 import parse_exhibit
    from tests.scraper.test_sec_ex21_layouts import EXITO
    subs = parse_exhibit(EXITO, "Almacenes Exito S.A.")
    subs.append({"name": "Orphan S.A.", "jurisdiction": "Uruguay", "stake_percent": 60.0,
                 "parent": "Unlisted Holdco S.A.", "parent_basis": "column"})
    data = {"subsidiaries": subs, "form": "20-F", "filing_date": "2025-04-30",
            "url": "https://www.sec.gov/Archives/edgar/data/1957146/000121390025037091/ex8-1.htm"}
    _exito(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        result = runner_sec_filings.run_sec_ex21("Almacenes Exito")
    assert result["status"] == "ok" and result["unresolved_parents"] == 1
    edges = _owns(it_db)
    malls = it_db.run_command("MATCH (e:Entity {name: 'Patrimonio Autónomo Viva Malls'}) RETURN e.id AS id")[0]["id"]
    assert edges[(malls, "Patrimonio Autónomo Viva Laureles")][::3] == ("direct", 80.0)
    assert edges[(malls, "Patrimonio Autónomo Viva Laureles")][1] == "ex21_column"
    assert ("exito", "Patrimonio Autónomo Viva Laureles") not in edges
    assert edges[("exito", "Patrimonio Autónomo Viva Malls")][:2] == ("direct", "ex21_column")
    assert edges[("exito", "Patrimonio Autónomo Viva Malls")][3] == 51.0
    assert edges[("exito", "Orphan S.A.")][:2] == (None, None)
    assert edges[("exito", "Orphan S.A.")][3] is None, "the unlisted parent's stake is not the filer's"
    # a parent named by a column is a table cell like the rest: the edge stays a
    # `table` reading; the appended orphan row had no grade and gets none
    assert edges[(malls, "Patrimonio Autónomo Viva Laureles")][4] == "table"
    assert edges[("exito", "Patrimonio Autónomo Viva Malls")][4] == "table"
    assert edges[("exito", "Orphan S.A.")][4] is None


def test_one_name_in_two_countries_is_two_nodes(it_db):
    # Lavoro lists "Agrointegral Andina S.A.S." in Colombia and in Ecuador; an
    # earlier node of that name without a country is the first of them
    it_db.run_command(
        "CREATE (:Entity {id: 'lavoro', name: 'Lavoro Ltd', name_normalized: 'lavoro', "
        "search_text: 'Lavoro Ltd', type: 'company', sec_cik: '0001945711'})")
    it_db.run_command(
        "CREATE (:Entity {id: 'old', name: 'Agrointegral Andina S.A.S.', "
        "name_normalized: 'agrointegral andina', search_text: 'Agrointegral Andina S.A.S.', type: 'company'})")
    data = {"subsidiaries": [{"name": "Agrointegral Andina S.A.S.", "jurisdiction": "Colombia"},
                             {"name": "Agrointegral Andina S.A.S.", "jurisdiction": "Ecuador"},
                             {"name": "Union Agro S.A.", "jurisdiction": "Brazil"}],
            "form": "20-F", "filing_date": "2025-10-15",
            "url": "https://www.sec.gov/Archives/edgar/data/1945711/000155485525002351/ex81_2.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        assert runner_sec_filings.run_sec_ex21("Lavoro")["total"] == 3
        runner_sec_filings.run_sec_ex21("Lavoro", force=True)
    rows = it_db.run_command(
        "MATCH (:Entity {id: 'lavoro'})-[:OWNS]->(b:Entity {name: 'Agrointegral Andina S.A.S.'}) "
        "RETURN b.id AS id, b.country AS country")
    assert sorted((r["id"] == "old", r["country"]) for r in rows) == [(False, "EC"), (True, "CO")]
    n = it_db.run_sql("SELECT count(*) AS n FROM Entity WHERE name = 'Agrointegral Andina S.A.S.'")[0]["n"]
    assert n == 2, "a re-read finds both again, creates no third"


def test_namesakes_of_the_filer_abroad_are_its_subsidiaries(it_db):
    # Perfect Corp. (Cayman) lists a "Perfect Corp." in Japan and one in the US:
    # neither is the filer, nor each other
    it_db.run_command(
        "CREATE (:Entity {id: 'perfect', name: 'Perfect Corp.', name_normalized: 'perfect', country: 'KY', "
        "search_text: 'Perfect Corp.', type: 'company', sec_cik: '0001847584'})")
    data = {"subsidiaries": [{"name": "Perfect Corp.", "jurisdiction": "Japan"},
                             {"name": "Perfect Corp.", "jurisdiction": "United States"},
                             {"name": "Perfect Mobile Corp.", "jurisdiction": "Taiwan"}],
            "form": "20-F", "filing_date": "2026-03-27",
            "url": "https://www.sec.gov/Archives/edgar/data/1847584/000000000026000001/ex8-1.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        assert runner_sec_filings.run_sec_ex21("Perfect Corp")["total"] == 3
    rows = it_db.run_command(
        "MATCH (:Entity {id: 'perfect'})-[:OWNS]->(b:Entity {name: 'Perfect Corp.'}) "
        "RETURN b.id AS id, b.country AS country")
    assert sorted(r["country"] for r in rows) == ["JP", "US"] and all(r["id"] != "perfect" for r in rows)
    assert it_db.run_command("MATCH (e:Entity {id: 'perfect'}) RETURN e.country AS c")[0]["c"] == "KY"



def test_one_name_key_in_three_countries_is_three_nodes(it_db):
    # Chubb's list: "Chubb Company Services Limited" (England), "Chubb Services
    # Limited" (Cayman) and "Chubb Services Corporation" (Illinois) share the
    # name key once "Company", "Services" and the suffix are dropped — dev drew
    # one node with three parents at 100 % (2026-10-25). The writer refuses the
    # namesake abroad for every dated row; since 2026-10-30 "Company" inside a
    # name stays, so the English one keys apart anyway.
    it_db.run_command(
        "CREATE (:Entity {id: 'chubb', name: 'Chubb Limited', name_normalized: 'chubb', country: 'CH', "
        "search_text: 'Chubb Limited', type: 'company', sec_cik: '0000896159'})")
    data = {"subsidiaries": [{"name": "Chubb Company Services Limited", "jurisdiction": "England & Wales"},
                             {"name": "Chubb Services Limited", "jurisdiction": "Cayman Islands"},
                             {"name": "Chubb Services Corporation", "jurisdiction": "USA (Illinois)"}],
            "form": "10-K", "filing_date": "2026-02-27",
            "url": "https://www.sec.gov/Archives/edgar/data/896159/000089615926000005/cb-12312025xex211.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        assert runner_sec_filings.run_sec_ex21("Chubb")["total"] == 3
        runner_sec_filings.run_sec_ex21("Chubb", force=True)
    rows = it_db.run_command(
        "MATCH (:Entity {id: 'chubb'})-[:OWNS]->(b:Entity) RETURN b.name AS name, b.country AS country")
    assert sorted((r["name"], r["country"]) for r in rows) == [
        ("Chubb Company Services Limited", "GB"), ("Chubb Services Corporation", "US"),
        ("Chubb Services Limited", "KY")]
    assert it_db.run_sql("SELECT count(*) AS n FROM Entity WHERE name_normalized = 'chubb services'")[0]["n"] == 2
    assert it_db.run_sql("SELECT count(*) AS n FROM Entity WHERE name_normalized = 'chubb company services'")[0]["n"] == 1


def test_the_filers_statement_of_no_subsidiaries_is_a_status_and_closes_the_gate(it_db):
    """Findings item 82(a): ESS Tech's Exhibit 21.1 reads "None." — the run reports
    `no_subsidiaries` (not `no_exhibit`), stamps the filing as ingested, and the
    next run is `fresh`; nothing is written."""
    it_db.run_command(
        "CREATE (:Entity {id: 'ess', name: 'ESS Tech, Inc.', name_normalized: 'ess tech', country: 'US', "
        "search_text: 'ESS Tech, Inc.', type: 'company', sec_cik: '0001819438'})")
    data = {"subsidiaries": [], "none_stated": True, "form": "10-K", "filing_date": "2026-03-02",
            "url": "https://www.sec.gov/Archives/edgar/data/1819438/000181943826000012/exhibit211-listofsubsidiar.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        first = runner_sec_filings.run_sec_ex21("ESS Tech")
        again = runner_sec_filings.run_sec_ex21("ESS Tech")
    assert first["status"] == "no_subsidiaries" and first["total"] == 0 and first["url"] == data["url"]
    assert again["status"] == "fresh"
    assert it_db.run_sql("SELECT sec_ex21_ingested AS u FROM Entity WHERE id = 'ess'")[0]["u"] == data["url"]
    assert it_db.run_command("MATCH (:Entity {id: 'ess'})-[r:OWNS]->() RETURN count(r) AS n")[0]["n"] == 0
    runs = it_db.run_sql("SELECT status, error AS note FROM ScrapeRun WHERE source = 'sec-ex21' ORDER BY started_at")
    assert [(r["status"], r["note"]) for r in runs][0] == ("skipped", "no subsidiaries stated")   # the run log's note column


def test_a_row_stating_another_legal_form_is_not_the_listed_namesake(it_db):
    """Findings item 87: VIAVI's "Flex Co., Ltd." (China) met FLEX LTD. — the
    Singapore electronics group, an EDGAR filer whose node had no country yet —
    on the stem "flex", and taught it "China". A register-identified node is
    not a row that states another legal form: the row gets its own node, the
    listed company keeps its blank; a row without a form still finds the
    register node of its name ("Apple Operations Europe"), and one with the
    same form too ("Google LLC")."""
    it_db.run_command(
        "CREATE (:Entity {id: 'viavi', name: 'VIAVI Solutions Inc.', name_normalized: 'viavi solutions', country: 'US', "
        "search_text: 'VIAVI Solutions Inc.', type: 'company', sec_cik: '0000912093'})")
    it_db.run_command(
        "CREATE (:Entity {id: 'sec:0000866374', name: 'FLEX LTD.', name_normalized: 'flex', "
        "search_text: 'FLEX LTD.', type: 'company', sec_cik: '0000866374', source_id: 'sec-edgar'})")
    it_db.run_command(
        "CREATE (:Entity {id: 'lei:549300EN330M4ZVN5681', name: 'APPLE OPERATIONS EUROPE LIMITED', "
        "name_normalized: 'apple operations europe', country: 'IE', search_text: 'APPLE OPERATIONS EUROPE LIMITED', "
        "type: 'company', lei_id: '549300EN330M4ZVN5681'})")
    it_db.run_command(
        "CREATE (:Entity {id: 'lei:7ZW8QJWVPR4P1J1KQY45', name: 'Google LLC', name_normalized: 'google', country: 'US', "
        "search_text: 'Google LLC', type: 'company', lei_id: '7ZW8QJWVPR4P1J1KQY45'})")
    data = {"subsidiaries": [{"name": "Flex Co., Ltd.", "jurisdiction": "China"},
                             {"name": "Apple Operations Europe", "jurisdiction": "Ireland"},
                             {"name": "Google LLC", "jurisdiction": "Delaware"}],
            "form": "10-K", "filing_date": "2026-08-13",
            "url": "https://www.sec.gov/Archives/edgar/data/912093/000162828026056765/viavq4fy26ex2x211xsubsidia.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        result = runner_sec_filings.run_sec_ex21("VIAVI Solutions")
    assert result["status"] == "ok"
    rows = {r["id"]: r for r in it_db.run_command(
        "MATCH (:Entity {id: 'viavi'})-[:OWNS]->(b:Entity) RETURN b.id AS id, b.name AS name, b.country AS country")}
    assert "sec:0000866374" not in rows                                   # not the listed company
    [flex] = [r for r in rows.values() if r["name"] == "Flex Co., Ltd."]
    assert flex["country"] == "CN" and not flex["id"].startswith(("sec:", "lei:"))   # its own node, in China
    assert it_db.run_sql("SELECT country FROM Entity WHERE id = 'sec:0000866374'")[0]["country"] is None  # learned nothing
    assert "lei:549300EN330M4ZVN5681" in rows and "lei:7ZW8QJWVPR4P1J1KQY45" in rows   # the register nodes, as before
    assert it_db.run_sql("SELECT count(*) AS n FROM Entity WHERE name_normalized = 'apple operations europe'")[0]["n"] == 1


def test_a_place_in_the_filers_spelling_keeps_the_namesakes_abroad_apart(it_db):
    """Findings item 410, Infosys' list: "U.K." was no place the reader knew, so
    "BASE life science Ltd." landed on the Swiss AG, and "Infy Consulting
    Company Ltd" on the British or on the Dutch company, by chance."""
    _apple(it_db)
    for id_, name, key, country, lei in (
            ("ag", "BASE life science AG", "base life science", "CH", None),
            ("bv", "Infy Consulting B.V.", "infy consulting", "NL", None),
            ("lei:254900CW31RVXO73W158", "INFY CONSULTING COMPANY LIMITED", "infy consulting", "GB",
             "254900CW31RVXO73W158")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $name, name_normalized: $key, search_text: $name, "
                          "type: 'company', country: $country, lei_id: $lei})",
                          {"id": id_, "name": name, "key": key, "country": country, "lei": lei})
    data = {**APPLE_DATA, "subsidiaries": [
        {"name": "BASE life science Ltd.", "jurisdiction": "U.K."},
        {"name": "Infy Consulting Company Ltd", "jurisdiction": "U.K."}]}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        assert runner_sec_filings.run_sec_ex21("Apple")["unmapped_jurisdictions"] == 0
    rows = [dict(r) for r in it_db.run_command(
        "MATCH (:Entity {id: 'apple'})-[:OWNS]->(b:Entity) RETURN b.id AS id, b.name AS name, b.country AS country")]
    assert {(r["name"], r["country"]) for r in rows} == {("BASE life science Ltd.", "GB"),
                                                         ("INFY CONSULTING COMPANY LIMITED", "GB")}
    assert not {"ag", "bv"} & {r["id"] for r in rows}


def test_a_row_without_a_jurisdiction_still_folds_onto_the_namesake(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'chubb', name: 'Chubb Limited', name_normalized: 'chubb', country: 'CH', "
        "search_text: 'Chubb Limited', type: 'company', sec_cik: '0000896159'})")
    it_db.run_command(
        "CREATE (:Entity {id: 'svc', name: 'Chubb Services Corporation', name_normalized: 'chubb services', "
        "country: 'US', search_text: 'Chubb Services Corporation', type: 'company'})")
    data = {"subsidiaries": [{"name": "Chubb Services Corporation", "jurisdiction": ""}],
            "form": "10-K", "filing_date": "2026-02-27",
            "url": "https://www.sec.gov/Archives/edgar/data/896159/000089615926000005/cb-12312025xex211.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        runner_sec_filings.run_sec_ex21("Chubb")
    rows = it_db.run_command("MATCH (:Entity {id: 'chubb'})-[:OWNS]->(b:Entity) RETURN b.id AS id")
    assert [r["id"] for r in rows] == ["svc"]


def test_a_namesake_without_a_country_learns_it_rather_than_being_doubled(it_db):
    it_db.run_command(
        "CREATE (:Entity {id: 'chubb', name: 'Chubb Limited', name_normalized: 'chubb', country: 'CH', "
        "search_text: 'Chubb Limited', type: 'company', sec_cik: '0000896159'})")
    it_db.run_command(
        "CREATE (:Entity {id: 'svc', name: 'Chubb Services Corporation', name_normalized: 'chubb services', "
        "search_text: 'Chubb Services Corporation', type: 'company'})")
    data = {"subsidiaries": [{"name": "Chubb Services Corporation", "jurisdiction": "USA (Illinois)"}],
            "form": "10-K", "filing_date": "2026-02-27",
            "url": "https://www.sec.gov/Archives/edgar/data/896159/000089615926000005/cb-12312025xex211.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        runner_sec_filings.run_sec_ex21("Chubb")
    rows = it_db.run_command("MATCH (:Entity {id: 'chubb'})-[:OWNS]->(b:Entity) RETURN b.id AS id, b.country AS c")
    assert [(r["id"], r["c"]) for r in rows] == [("svc", "US")]


def test_lead_in_headings_draw_the_tree_and_an_unlisted_one_keeps_the_stake(it_db):
    # Interactive Brokers heads each table "The following is a list of
    # subsidiaries of IBG LLC:"; a heading naming a company the list does not
    # carry (Hafnia's "HAFNIA LIMITED – EXHIBIT 8.") is the filer, and its
    # rows keep their stakes on the filer's edges
    from app.scraper.sec_ex21 import parse_exhibit

    def table(rows):
        return ("<table><tr><td>Name</td><td>Jurisdiction</td><td>Ownership</td></tr>"
                + "".join(f"<tr><td>{n}</td><td>{p}</td><td>{s}</td></tr>" for n, p, s in rows) + "</table>")
    html = ("<p>Subsidiaries of APPLE COMPUTER – EXHIBIT 21.</p>"
            + table([("IBG LLC", "Connecticut, U.S.A.", "75%")])
            + "<p>The following is a list of subsidiaries of IBG LLC:</p>"
            + table([("IB Exchange Corp.", "Delaware, U.S.A.", "100%")])
            + "<p>The following is a list of subsidiaries of IB Exchange Corp:</p>"
            + table([("Interactive Brokers Canada Inc.", "Canada", "100%")]))
    data = {"subsidiaries": parse_exhibit(html, "Apple Inc."), "form": "10-K", "filing_date": "2026-02-27",
            "url": "https://www.sec.gov/Archives/edgar/data/320193/000032019326000010/ex21.htm"}
    _apple(it_db)
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        result = runner_sec_filings.run_sec_ex21("Apple")
    assert result["status"] == "ok" and result["unresolved_parents"] == 0
    edges = _owns(it_db)
    ids = {r["name"]: r["id"] for r in it_db.run_command("MATCH (e:Entity) RETURN e.name AS name, e.id AS id")}
    assert edges[("apple", "IBG LLC")][3] == 75.0
    assert edges[(ids["IBG LLC"], "IB Exchange Corp.")][:2] == ("direct", "ex21_heading")
    assert edges[(ids["IB Exchange Corp."], "Interactive Brokers Canada Inc.")][:2] == ("direct", "ex21_heading")
    assert ("apple", "Interactive Brokers Canada Inc.") not in edges


def test_a_company_without_a_10k_yet_is_read_from_its_s1_until_the_first_10k(it_db):
    # SpaceX (findings item 77): S-1 of 2026-05-20, listed 2026-06-12, only
    # 10-Qs since — the list is the S-1's Exhibit 21.1, as of the S-1
    from pathlib import Path
    fx = Path(__file__).parent.parent / "scraper" / "fixtures"
    base = "https://www.sec.gov/Archives/edgar/data/1181412/000162828026036936/"
    it_db.run_command(
        "CREATE (:Entity {id: 'spacex', name: 'SPACE EXPLORATION TECHNOLOGIES CORP', "
        "name_normalized: 'space exploration technologies', search_text: 'SpaceX', "
        "type: 'company', sec_cik: '0001181412'})")
    s1 = [{"url": base + n, "form": "S-1", "filing_date": "2026-05-20",
           "accession": "0001628280-26-036936", "period": None}
          for n in ("exhibit21-sx1.htm", "exhibit211-sx1.htm")]

    def doc(url):
        return (fx / ("spacex_s1_ex21_merger_head.htm" if url.endswith("exhibit21-sx1.htm")
                      else "spacex_s1_ex211.htm")).read_text()

    with patch("app.scraper.sec_ex21.annual_filings", return_value=[]), \
         patch("app.scraper.sec_ex21._all_filings",
               return_value=[("10-Q", "0001628280-26-066880", "2026-10-22", "2026-09-30", ""),
                             ("S-1", "0001628280-26-036936", "2026-05-20", "", "333-290001")]), \
         patch("app.scraper.sec_ex21.exhibit_candidates", return_value=s1), \
         patch("app.scraper.sec_ex21.co_registrants", return_value=[]), \
         patch("app.scraper.sec_ex21._get_text", side_effect=doc):
        result = runner_sec_filings.run_sec_ex21("SpaceX")
    assert result["status"] == "ok" and result["total"] == 4 and result["registration"] is True
    rows = it_db.run_command(
        "MATCH (:Entity {id:'spacex'})-[r:OWNS]->(b:Entity) "
        "RETURN b.name AS name, b.jurisdiction_code AS jc, r.filing_type AS ft, r.since AS since, "
        "r.source_date AS asof, r.source_url AS url")
    got = {r["name"]: dict(r) for r in rows}
    assert set(got) == {"X Corp.", "X.AI LLC", "CTC Property LLC", "SpaceX Services Inc."}
    assert got["CTC Property LLC"] == {"name": "CTC Property LLC", "jc": "US-WY", "ft": "EX-21",
                                       "since": None, "asof": "2026-05-20",
                                       "url": base + "exhibit211-sx1.htm"}
    claims = it_db.run_command(
        "MATCH (c:Claim) WHERE c.from_id = 'spacex' AND c.kind = 'owns' RETURN c.filing_type AS ft")
    assert [c["ft"] for c in claims] == ["EX-21"] * 4
    note = it_db.run_command("MATCH (r:ScrapeRun {source: 'sec-ex21'}) RETURN r.error AS note")
    assert "list of the S-1 of 2026-05-20, no annual filing yet" in (note[0]["note"] or "")

    # The first 10-K names only X Corp.: its list replaces the S-1's, the rest is dimmed
    tenk = {"subsidiaries": [{"name": "X Corp.", "jurisdiction": "Nevada"}],
            "form": "10-K", "filing_date": "2027-02-25",
            "url": "https://www.sec.gov/Archives/edgar/data/1181412/000162828027000001/ex21.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=tenk):
        assert runner_sec_filings.run_sec_ex21("SpaceX")["status"] == "ok"
    rows = it_db.run_command(
        "MATCH (:Entity {id:'spacex'})-[r:OWNS]->(b:Entity) "
        "RETURN b.name AS name, r.stale AS stale, r.source_date AS asof")
    got = {r["name"]: (r["stale"], r["asof"]) for r in rows}
    assert got["X Corp."] == (False, "2027-02-25")
    assert got["CTC Property LLC"] == (True, "2026-05-20")


def test_a_list_no_filename_pattern_finds_is_read_by_its_declared_type(it_db):
    # AMD (findings item 81): the 10-K's list is `exh_21-10kfy25.htm`, which no
    # filename pattern finds; the filing index page declares it EX-21
    from pathlib import Path
    fx = Path(__file__).parent.parent / "scraper" / "fixtures"
    base = "https://www.sec.gov/Archives/edgar/data/2488/000000248826000018/"
    it_db.run_command(
        "CREATE (:Entity {id: 'amd', name: 'ADVANCED MICRO DEVICES INC', "
        "name_normalized: 'advanced micro devices', search_text: 'AMD', "
        "type: 'company', sec_cik: '0000002488'})")
    subs = {"filings": {"recent": {"form": ["10-K"], "accessionNumber": ["0000002488-26-000018"],
                                   "filingDate": ["2026-02-04"], "reportDate": ["2025-12-27"]}}}

    def text(url):
        if url == base + "0000002488-26-000018-index.htm":
            return (fx / "amd_10k_2026_index.htm").read_text()
        if url == base + "exh_21-10kfy25.htm":
            return (fx / "amd_exh21_10kfy25.htm").read_text()
        raise AssertionError(f"unexpected request {url}")

    with patch("app.scraper.sec_ex21._get", return_value=subs), \
         patch("app.scraper.sec_ex21.co_registrants", return_value=[]), \
         patch("app.scraper.sec_ex21._get_text", side_effect=text):
        result = runner_sec_filings.run_sec_ex21("AMD")
    rows = it_db.run_command(
        "MATCH (:Entity {id:'amd'})-[r:OWNS]->(b:Entity) "
        "RETURN b.name AS name, r.filing_type AS ft, r.source_url AS url, r.source_date AS asof")
    got = {r["name"]: dict(r) for r in rows}
    # 91 rows parsed, 91 written. Until item 87 'Advanced Micro Devices GmbH'
    # landed on AMD itself by its name without the legal form (findings item
    # 83, 90 edges); a register-identified node is not a row that states
    # another legal form, so the German subsidiary is a node of its own
    assert result["status"] == "ok" and result["total"] == 91 and len(got) == 91
    assert "Advanced Micro Devices GmbH" in got
    gmbh = it_db.run_sql("SELECT id, country FROM Entity WHERE name = 'Advanced Micro Devices GmbH'")
    assert len(gmbh) == 1 and gmbh[0]["id"] != "amd" and gmbh[0]["country"] == "DE"
    assert it_db.run_sql("SELECT country FROM Entity WHERE id = 'amd'")[0]["country"] is None   # AMD learned nothing
    assert got["Xilinx Development Corporation"] == {
        "name": "Xilinx Development Corporation", "ft": "EX-21",
        "url": base + "exh_21-10kfy25.htm", "asof": "2026-02-04"}


def test_a_rows_other_names_reach_the_node(it_db):
    # findings item 80: "(f/k/a …)" and "(d/b/a …)" are lifted off the name
    # by the parser; the writer keeps them as the node's former names and
    # aliases, and search finds the node by them
    _apple(it_db)
    data = {**APPLE_DATA, "subsidiaries": [
        {"name": "ACRES Realty Funding, Inc.", "jurisdiction": "Delaware",
         "former_names": ["RCC Real Estate, Inc."]},
        {"name": "Ameren Illinois Company", "jurisdiction": "Illinois", "aliases": ["Ameren Illinois"]}]}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        assert runner_sec_filings.run_sec_ex21("Apple")["status"] == "ok"
    got = {dict(r)["name"]: dict(r) for r in it_db.run_command(
        "MATCH (:Entity {id:'apple'})-[:OWNS]->(b:Entity) "
        "RETURN b.name AS name, b.aliases AS aliases, b.former_names AS former, b.search_text AS st")}
    acres = got["ACRES Realty Funding, Inc."]
    from app import former_names
    # undated, as the row states no date ("NAME|", app.former_names' form)
    assert former_names.names(acres["former"]) == ["RCC Real Estate, Inc."]
    assert former_names.parse(acres["former"][0])[1] is None
    assert "RCC Real Estate, Inc." in acres["aliases"]
    ameren = got["Ameren Illinois Company"]
    assert ameren["aliases"] == ["Ameren Illinois"] and not ameren["former"]
    assert "Ameren Illinois" in ameren["st"]
    # a second read of the same list merges, never duplicates
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        runner_sec_filings.run_sec_ex21("Apple", force=True)
    again = it_db.run_command("MATCH (b:Entity {name:'Ameren Illinois Company'}) RETURN b.aliases AS a")
    assert [dict(r)["a"] for r in again] == [["Ameren Illinois"]]


def test_a_filer_s_spac_name_does_not_keep_its_namesake_row_on_it(it_db):
    # findings item 83: Symbotic Inc.'s list names "Symbotic LLC" (Delaware);
    # the filer's former SPAC name "SVF Investment Corp. 3" ends in no legal
    # form, and that alone kept the row on the filer — 11 of 12 written
    it_db.run_command(
        "CREATE (:Entity {id: 'sec:0001837240', name: 'Symbotic Inc.', name_normalized: 'symbotic', "
        "search_text: 'Symbotic Inc.', type: 'company', sec_cik: '0001837240', country: 'US', "
        "former_names: ['SVF Investment Corp. 3|2022-06-03', 'SVF Investment III Corp.|2020-12-21']})")
    data = {"subsidiaries": [{"name": "Symbotic Holdings LLC", "jurisdiction": "Delaware"},
                             {"name": "Symbotic LLC", "jurisdiction": "Delaware"}],
            "form": "10-K", "filing_date": "2025-11-26",
            "url": "https://www.sec.gov/Archives/edgar/data/1837240/000183724025000278/"
                   "exhibit211-listofsubsidiar.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data):
        result = runner_sec_filings.run_sec_ex21("Symbotic Inc.")
    names = {dict(r)["name"] for r in it_db.run_command(
        "MATCH (:Entity {id:'sec:0001837240'})-[:OWNS]->(b:Entity) RETURN b.name AS name")}
    assert result["total"] == 2 and names == {"Symbotic Holdings LLC", "Symbotic LLC"}


def test_a_row_in_a_state_takes_the_namesake_registered_there_not_the_filer(it_db):
    # findings item 112: Quaker Houghton (CIK 81362, Pennsylvania) lists "Quaker
    # Chemical Corporation" in Delaware; the name key met the filer first, which
    # dropped the row as the filer's own, while GLEIF's node of that name is
    # registered in Delaware. A namesake registered in another state is no
    # candidate at all.
    it_db.run_command(
        "CREATE (:Entity {id: 'quaker', name: 'QUAKER CHEMICAL CORP', name_normalized: 'quaker chemical', "
        "country: 'US', search_text: 'QUAKER CHEMICAL CORP', type: 'company', sec_cik: '0000081362'})")
    it_db.run_command(
        "CREATE (:Entity {id: 'lei:549300PJQ1R3WCWCPS54', name: 'QUAKER CHEMICAL CORPORATION', "
        "name_normalized: 'quaker chemical', country: 'US', jurisdiction_code: 'US-DE', type: 'company', "
        "search_text: 'QUAKER CHEMICAL CORPORATION', lei_id: '549300PJQ1R3WCWCPS54'})")
    it_db.run_command(
        "CREATE (:Entity {id: 'il', name: 'Coral Chemical Company, LLC', name_normalized: 'coral chemical', "
        "country: 'US', jurisdiction_code: 'US-IL', type: 'company', search_text: 'Coral Chemical Company, LLC'})")
    data = {"subsidiaries": [{"name": "Quaker Chemical Corporation", "jurisdiction": "DE"},
                             {"name": "Coral Chemical Company, LLC", "jurisdiction": "Delaware"}],
            "form": "10-K", "filing_date": "2026-02-23",
            "url": "https://www.sec.gov/Archives/edgar/data/81362/000162828026010694/kwr-20251231xex21.htm"}
    with patch("app.scraper.sec_ex21.fetch_subsidiaries", return_value=data), \
         patch("app.scraper.sec_filer.fetch_filer_identity", return_value=("QUAKER CHEMICAL CORP", "US-PA")):
        assert runner_sec_filings.run_sec_ex21("Quaker Chemical")["total"] == 2
    rows = it_db.run_command(
        "MATCH (:Entity {id: 'quaker'})-[:OWNS]->(b:Entity) RETURN b.id AS id, b.jurisdiction_code AS j")
    ids = {r["id"]: r["j"] for r in rows}
    assert ids.pop("lei:549300PJQ1R3WCWCPS54") == "US-DE"
    assert list(ids.values()) == ["US-DE"] and "il" not in ids, "the Illinois namesake is another company"
    assert it_db.run_sql("SELECT count(*) AS n FROM Entity WHERE name_normalized = 'quaker chemical'")[0]["n"] == 2
