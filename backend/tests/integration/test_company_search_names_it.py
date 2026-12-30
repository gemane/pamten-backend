"""A company is found by everything its node calls it, whichever writer touched it last
(findings item 411). Eight writers made the search text of the names they knew; the night
after a rebuild GLEIF's update wrote it from GLEIF's, and "Foxconn" found the subsidiaries only."""
from unittest.mock import patch

import pytest

from app.db.arcadedb import run_sql
from app.searchable import of_company

pytestmark = pytest.mark.integration

LEI = "30030004CM3GSZXX7O56"
HON_HAI = {"name": "鸿海精密工业股份有限公司", "name_normalized": "鸿海精密工业", "name_credibility": 92, "lei_id": LEI,
           "other_names": ["Hon Hai Precision Industry Co., Ltd."], "gleif_trading_names": ["Hon Hai Technology Group"],
           "gleif_former_names": ["Hon Hai Plastics Corp|1982-01-01"], "registration_number": "04541302",
           "type": "company", "source_id": "gleif"}
WORDS = ("precision", "technology", "plastics", "04541302")


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    from app.config import settings
    from app.scraper import sources
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_WIKIDATA_ENABLED", True)
    monkeypatch.setattr(sources, "get_source_enabled", lambda _n: True)


def _gleif(node_id=f"lei:{LEI}", **changes):
    """One row of the nightly update, or of an import."""
    from app.scraper.bulk_import import _BatchWriter
    batch = _BatchWriter()
    batch.entity(node_id, {**HON_HAI, **changes})
    batch.flush()


def _wikidata(label="Foxconn", aliases=("Hon Hai",), description="electronics manufacturer", **ids):
    from app.scraper.runner import _upsert_entity
    return _upsert_entity(label, None, None, description, "Q463094", lei=ids.pop("lei", LEI), aliases=list(aliases),
                          source_id="wikidata", credibility_score=60, **ids)


def _node(node_id=f"lei:{LEI}"):
    [row] = run_sql("SELECT FROM Entity WHERE id = :id", {"id": node_id})
    assert row["search_text"] == of_company(row)           # whoever wrote last, the text is the whole node's
    return row


def _found_by(*words):
    from app.routers.search import search
    return {w: [r["node"]["id"] for r in search(q=w, limit=10) if r["type"] == "Entity"] for w in words}


def test_the_label_wikidata_gives_outlives_the_nightly_update(it_db):
    _gleif()
    assert _wikidata() == f"lei:{LEI}"
    assert _node()["name"] == HON_HAI["name"] and _node()["aliases"] == ["Foxconn", "Hon Hai"]
    _gleif()                                               # 04:30, the next morning
    assert _node()["aliases"] == ["Foxconn", "Hon Hai"]
    assert _found_by("Foxconn", "electronics", *WORDS) == {w: [f"lei:{LEI}"] for w in ("Foxconn", "electronics", *WORDS)}


def test_a_name_gleif_no_longer_states_finds_nobody(it_db):
    _gleif()
    _gleif(gleif_trading_names=[], registration_number=None)
    assert _node()["registration_number"] is None
    assert _found_by("technology", "04541302", "plastics") == {"technology": [], "04541302": [], "plastics": [f"lei:{LEI}"]}


def test_a_filer_keeps_gleif_s_names_and_gleif_the_filer_s(it_db):
    """Comcast's former name in GLEIF was gone when its filings were read; and back the other way."""
    from app.scraper.graph_writer import _upsert_entity_by_name
    _gleif()
    def edgar(*former):
        _upsert_entity_by_name(name="HON HAI PRECISION INDUSTRY CO LTD", entity_type="company", cik="0001234567", lei=LEI,
                               source_id="sec", register_name=True, former_names=list(former))
        return _node()
    edgar()
    assert edgar("CONNECTOR WORKS INC|1999-02-03")["aliases"] == [HON_HAI["name"], "CONNECTOR WORKS INC"]
    _wikidata()
    node = _node()
    assert (node["name"], node["name_credibility"]) == ("HON HAI PRECISION INDUSTRY CO LTD", 98)
    assert node["aliases"] == [HON_HAI["name"], "CONNECTOR WORKS INC", "Foxconn", "Hon Hai"]
    _gleif()
    assert _node()["former_names"] == ["CONNECTOR WORKS INC|1999-02-03"]
    assert _found_by("connector", "Foxconn", "鸿海精密工业股份有限公司", *WORDS) == {
        w: [f"lei:{LEI}"] for w in ("connector", "Foxconn", "鸿海精密工业股份有限公司", *WORDS)}


def test_a_merge_brings_every_list_of_names(it_db):
    from app.scraper.maintenance import merge_entities_by_id
    it_db.run_command("CREATE (:Entity {id: 'stays', name: 'Sample Holding', name_credibility: 98, type: 'company', "
                      "search_text: 'Sample Holding'})")
    _gleif("goes")
    merge_entities_by_id("stays", "goes", apply=True)
    assert set(_node("stays")["gleif_former_names"]) == {"Hon Hai Plastics Corp|1982-01-01"}
    assert _found_by(*WORDS) == {w: ["stays"] for w in WORDS}


def test_the_company_register_s_former_names_join_the_aliases(it_db):
    from app.scraper.basic_company_data import _UpdateBatch
    it_db.run_command("CREATE (:Entity {id: 'gb-coh:00048839', name: 'Barclays Bank', name_credibility: 60, type: 'company', "
                      "aliases: ['Barclaycard'], registration_number: '00048839', search_text: 'Barclays Bank'})")
    batch = _UpdateBatch()
    batch.update("gb-coh:00048839", {"name": "BARCLAYS PLC", "name_credibility": 97, "aliases": ["BARCLAY & COMPANY"],
                                     "former_names": ["BARCLAY & COMPANY|1917-01-01"]})
    batch.update("gb-coh:00000009", {"name": "NOT IN THE GRAPH LTD", "aliases": []})
    batch.flush()
    assert _node("gb-coh:00048839")["aliases"] == ["Barclaycard", "BARCLAY & COMPANY"]
    assert _found_by("Barclaycard", "company", "00048839", "graph") == {
        **{w: ["gb-coh:00048839"] for w in ("Barclaycard", "company", "00048839")}, "graph": []}


def test_a_second_label_leaves_the_first(it_db):
    _gleif()
    _wikidata()
    _wikidata(label="Hon Hai Technology Group", aliases=["FIH"], description=None)
    assert _node()["aliases"] == ["Foxconn", "Hon Hai", "Hon Hai Technology Group", "FIH"]
    assert _node()["description"] == "electronics manufacturer" and _found_by("electronics")["electronics"]


def test_a_company_only_wikidata_names_takes_its_new_label(it_db):
    it_db.run_command("CREATE (:Entity {id: 'wd:Q463094', wikidata_id: 'Q463094', name: 'Old Label', name_credibility: 60, "
                      "type: 'company', search_text: 'Old Label'})")
    _wikidata(label="New Label", aliases=[], lei=None)
    node = _node("wd:Q463094")
    assert (node["name"], node["aliases"]) == ("New Label", ["Old Label"])


def test_opencorporates_number_finds_the_company(it_db):
    from app.scraper.runner_oc import _stamp_registration
    it_db.run_command("CREATE (:Entity {id: 'oc', name: 'Sample SA', type: 'company', search_text: 'Sample SA'})")
    _stamp_registration("oc", "pa", "155692169")
    _stamp_registration("oc", "pa", "999")                 # the number that stands stays, in the field and in the text
    assert _node("oc")["registration_number"] == "155692169"
    assert _found_by("155692169", "999") == {"155692169": ["oc"], "999": []}


def test_a_company_written_by_hand_is_found_and_keeps_its_other_names(it_db):
    from app.models.entity import EntityCreate
    from app.routers.entities import create_entity, update_entity
    who = {"role": "contributor"}
    made = create_entity(EntityCreate(name="Łódź Sample Works", type="company", description="a maker"), _=who)
    assert _node(made["id"])["name_normalized"] and _found_by("lodz", "maker") == {"lodz": [made["id"]], "maker": [made["id"]]}
    it_db.run_command("MATCH (e:Entity {id: $id}) SET e.aliases = ['Widzew'], e.registration_number = '77'", {"id": made["id"]})
    update_entity(made["id"], EntityCreate(name="Sample Works", type="company", revenue=5, revenue_currency="EUR",
                                           revenue_as_of=2025), _=who)
    assert [_node(made["id"])[k] for k in ("revenue", "revenue_currency", "revenue_as_of")] == [5.0, "EUR", 2025]
    node = _node(made["id"])
    assert (node["aliases"], node["name_normalized"]) == (["Widzew"], "sample works")
    assert _found_by("lodz", "Widzew", "77", "sample") == {"lodz": [], **{w: [made["id"]] for w in ("Widzew", "77", "sample")}}


def test_the_repair_command_writes_the_same_text(it_db):
    import types

    import manage
    _gleif()
    _wikidata()
    was = _node()["search_text"]
    it_db.run_command("MATCH (e:Entity) REMOVE e.search_text")
    it_db.run_command("CREATE (:Entity {id: 'nameless', type: 'company'})")
    with patch("builtins.print"):
        manage.cmd_backfill_search(types.SimpleNamespace(batch=1))
    assert _node()["search_text"] == was and _node("nameless")["search_text"] == ""
