"""A Wikidata item that states the LEI of another company of its name,
against a real ArcadeDB (findings item 429).

Vale's Q583268 describes the Brazilian miner and states the LEI of VALE in
Stains, France. GLEIF wrote the French company for it, and the miner's logo,
website and founding year stood there; Vale S.A. had no item. In production
both are in the graph from the start, and another company's item may name Vale
first, by its label alone. Only GLEIF's and Wikidata's answers are mocked."""
from unittest.mock import patch

import pytest

from app.db.arcadedb import run_sql
from app.scraper import runner
from app.scraper.register_pointer import golden_copy_record

pytestmark = pytest.mark.integration

MINER, FRENCH = "lei:254900SMTWBX7RU2SR20", "969500FCQ8OA16R17V29"
VALE = dict(name="Vale", founded=1942, revenue=None, description="multinational metals and mining corporation",
            wikidata_id="Q583268", aliases=["CVRD", "Vale S.A."], lei=[FRENCH], website="http://www.vale.com",
            source_id="wikidata")
AS_A_RELATION = {"qid": "Q583268", "name": "Vale", "label": "Vale", "leis": [FRENCH]}
FRENCH_RECORD = {"lei": FRENCH, "registration": {"status": "ISSUED"}, "entity": {
    "legalName": {"name": "VALE"}, "jurisdiction": "FR", "status": "ACTIVE",
    "legalAddress": {"addressLines": ["100 RUE DE L'AVENIR"], "city": "STAINS", "postalCode": "93240", "country": "FR"},
    "headquartersAddress": {"addressLines": ["25 RUE DE COURCELLES"], "city": "PARIS", "postalCode": "75008", "country": "FR"}}}


@pytest.fixture(autouse=True)
def answers():
    """What the item states; a test may change it."""
    item = {"countries": {"BR"}, "isins": {"BRVALEACNOR0"}, "names": {"Vale", "CVRD", "Vale S.A."}}
    with patch("app.scraper.sources.get_source_enabled", return_value=True), \
         patch("app.scraper.maintenance._sec_lei_check_enabled", return_value=False), \
         patch("app.scraper.register_pointer.fetch_gleif_record", side_effect=lambda lei: golden_copy_record(FRENCH_RECORD)), \
         patch("app.scraper.register_pointer.leis_of_isin", return_value=set()), \
         patch("app.scraper.legal_identity.gleif_parents", return_value=[]), \
         patch("app.scraper.wikidata.item_evidence", return_value=item):
        yield item


def _company(it_db, node_id, name, country, lei, cik=None):
    it_db.run_command("CREATE (:Entity {id: $id, name: $name, name_normalized: 'vale', search_text: $name, type: 'company', "
                      "lei_id: $lei, sec_cik: $cik, country: $country, hq_country: $country, active: true, name_credibility: 92})",
                      {"id": node_id, "name": name, "country": country, "lei": lei, "cik": cik})


def _miner(it_db):
    _company(it_db, MINER, "Vale S.A.", "BR", MINER[4:], "0000917851")


def _french(it_db):
    _company(it_db, f"lei:{FRENCH}", "VALE", "FR", FRENCH)


def _nodes():
    return {r["id"]: dict(r) for r in run_sql("SELECT id, wikidata_id, lei_id, website, founded, aliases, name FROM Entity")}


def test_the_item_enriches_the_company_it_describes(it_db):
    _miner(it_db)
    assert runner._upsert_entity(**VALE) == MINER
    nodes = _nodes()
    assert list(nodes) == [MINER]                                            # GLEIF writes no French company for it
    miner = nodes[MINER]
    assert (miner["wikidata_id"], miner["lei_id"], miner["name"]) == ("Q583268", MINER[4:], "Vale S.A.")
    assert miner["website"] == "http://www.vale.com" and miner["founded"] == 1942
    assert {"Vale", "CVRD"} <= set(miner["aliases"])
    # read once more, the LEI does not contradict the company it was found not to be
    assert runner._upsert_entity(**VALE) == MINER
    assert runner._resolve_related_company(AS_A_RELATION) == MINER
    # ... nor under a name the graph does not know it by
    assert runner._resolve_related_company({**AS_A_RELATION, "name": "Rio Doce", "label": "Rio Doce"}) == MINER


def test_also_with_both_companies_in_the_graph_and_the_label_alone(it_db):
    _french(it_db)                                                           # the first of the name "Vale" to be found
    _miner(it_db)
    assert runner._resolve_related_company(AS_A_RELATION) is None            # for the writer to attach the item
    assert runner._upsert_entity("Vale", None, None, None, "Q583268", lei=[FRENCH], source_id="wikidata",
                                 register_required=True) == MINER
    assert {k: n["wikidata_id"] for k, n in _nodes().items()} == {MINER: "Q583268", f"lei:{FRENCH}": None}


def test_a_filer_the_item_names_is_not_refused_for_the_lei(it_db):
    _miner(it_db)
    assert runner._upsert_entity(**VALE, sec_cik=["0000917851"]) == MINER


def test_a_company_without_an_lei_is_left_to_the_registers(it_db):
    """It may be the stated LEI's own: a filer GLEIF's record is not joined to yet."""
    _company(it_db, "sec:0000917851", "Vale S.A.", "BR", None, "0000917851")
    assert runner._upsert_entity(**VALE) == f"lei:{FRENCH}"
    assert _nodes()["sec:0000917851"]["wikidata_id"] is None


def test_an_item_of_the_other_country_goes_where_its_lei_says(it_db, answers):
    _miner(it_db)
    answers["countries"] = {"FR"}
    assert runner._upsert_entity(**VALE) == f"lei:{FRENCH}"
    assert {k: n["wikidata_id"] for k, n in _nodes().items()} == {MINER: None, f"lei:{FRENCH}": "Q583268"}


def test_an_item_that_sits_on_its_leis_company_stays(it_db):
    _miner(it_db)
    _french(it_db)
    it_db.run_command("MATCH (e:Entity {id: $id}) SET e.wikidata_id = 'Q583268'", {"id": f"lei:{FRENCH}"})
    assert runner._upsert_entity(**VALE) == f"lei:{FRENCH}"
    assert _nodes()[MINER]["wikidata_id"] is None
