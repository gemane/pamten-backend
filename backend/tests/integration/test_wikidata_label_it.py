"""Which company a Wikidata item is about by its label alone, against a real
ArcadeDB (findings items 430 and 475).

América Móvil's Q482267 states neither an LEI nor a CIK. Its label has the
name key of América Móvil B.V., a Dutch subsidiary, and not that of AMERICA
MOVIL SAB DE CV: the Mexican group's logo, website, founder and chief executive
stood on the subsidiary. VIAVI Solutions is the key of an Inc., an LLC and a
GmbH, and the first the database answered with was taken. Only Wikidata's
answer about the item, and GLEIF's, are mocked."""
from itertools import permutations
from unittest.mock import patch

import pytest

from app.db.arcadedb import run_sql
from app.scraper import runner

pytestmark = pytest.mark.integration

MOVIL = dict(name="América Móvil", founded=2000, revenue=None, description="Mexican telecommunications company",
             wikidata_id="Q482267", aliases=["America Movil"], website="http://www.americamovil.com", source_id="wikidata")
VIAVI = dict(name="VIAVI Solutions", founded=None, revenue=None, description="network testing", wikidata_id="Q28222763",
             aliases=["JDS Uniphase"], source_id="wikidata")


@pytest.fixture(autouse=True)
def countries():
    """The countries the item states; a test may change them."""
    stated = {"MX"}
    with patch("app.scraper.wikidata.item_evidence", return_value={"countries": stated, "isins": set(), "names": set()}):
        yield stated


def _company(it_db, node_id, name, key, country, **ids):
    it_db.run_command("CREATE (:Entity {id: $id, name: $name, name_normalized: $key, search_text: $name, type: 'company', "
                      "lei_id: $lei, sec_cik: $cik, country: $country, active: true, name_credibility: 92})",
                      {"id": node_id, "name": name, "key": key, "country": country, "lei": ids.get("lei"), "cik": ids.get("cik")})


def _nodes():
    return {r["id"]: dict(r) for r in run_sql("SELECT id, wikidata_id, website, founded, description, aliases, name FROM Entity")}


def _items():
    return {i: n["wikidata_id"] for i, n in _nodes().items() if n["wikidata_id"]}


def _movil(it_db):
    _company(it_db, "lei:NL", "América Móvil B.V.", "america movil", "NL", lei="NL")
    _company(it_db, "lei:MX", "AMERICA MOVIL SAB DE CV/", "america movil sab de cv/", "MX", lei="MX", cik="0001129137")


def test_a_subsidiary_abroad_does_not_take_the_groups_item(it_db):
    _movil(it_db)
    before = _nodes()
    # the query's node bears another name, legal form and all: the item gets its own
    assert runner._upsert_entity(**MOVIL, anchor="lei:MX") == "wd:Q482267"
    after = _nodes()
    assert after["wd:Q482267"]["website"] == "http://www.americamovil.com" and after["wd:Q482267"]["founded"] == 2000
    assert {i: after[i] for i in before} == before                             # nothing of it on the two
    assert runner._upsert_entity(**MOVIL, anchor="lei:MX") == "wd:Q482267"     # read once more
    assert len(_nodes()) == 3


def test_a_company_the_item_names_in_full_is_its_own_wherever_it_is(it_db, countries):
    """Heineken International B.V.'s item states France."""
    _movil(it_db)
    assert runner._upsert_entity(**{**MOVIL, "name": "América Móvil B.V.", "aliases": []}) == "lei:NL"
    countries.clear()                                                          # and one that states no country
    assert _items() == {"lei:NL": "Q482267"}


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_the_order_the_companies_were_written_in_does_not_decide(it_db, countries, order):
    countries.clear()
    countries.add("US")
    companies = [("u-gmbh", "Viavi Solutions GmbH", "DE", {}), ("u-llc", "Viavi Solutions LLC", "US", {}),
                 ("lei:INC", "VIAVI SOLUTIONS INC.", "US", {"lei": "INC"})]
    for i in order:
        node_id, name, country, ids = companies[i]
        _company(it_db, node_id, name, "viavi solutions", country, **ids)
    assert runner._upsert_entity(**VIAVI) == "lei:INC"
    assert _items() == {"lei:INC": "Q28222763"}


def test_of_two_alike_the_one_the_query_named(it_db):
    for cik in ("0000000001", "0000000002"):
        _company(it_db, f"sec:{cik}", "Viavi Solutions Inc", "viavi solutions", None, cik=cik)
    assert runner._upsert_entity(**{**VIAVI, "wikidata_id": "Q1"}) == "wd:Q1"        # nobody can tell which
    # ... and the entry of that item, which bears the label in full, is no place for a second one
    assert runner._upsert_entity(**{**VIAVI, "wikidata_id": "Q2"}, anchor="sec:0000000002") == "sec:0000000002"
    assert _items() == {"wd:Q1": "Q1", "sec:0000000002": "Q2"}


def test_the_register_is_asked_about_each_that_may_be_the_company(it_db):
    """The item states an LEI the graph lacks. Of its name are a company with
    another LEI, one abroad, two filers and a mere entry."""
    _company(it_db, "lei:OTHER", "Viavi Solutions LLC", "viavi solutions", "MX", lei="OTHER")
    _company(it_db, "sec:0000000003", "Viavi Solutions Ltd", "viavi solutions", "GB", cik="0000000003")
    for cik in ("0000000002", "0000000001"):
        _company(it_db, f"sec:{cik}", "Viavi Solutions Inc", "viavi solutions", "MX", cik=cik)
    _company(it_db, "u-mere", "VIAVI Solutions", "viavi solutions", "MX")
    item = {**VIAVI, "lei": ["STATED"]}
    with patch("app.scraper.register_pointer.described_company", return_value=None), \
         patch("app.scraper.register_pointer.attach_stated_lei", return_value=None), \
         patch("app.scraper.register_pointer.write_from_pointer", return_value="sec:0000000002") as asked:
        assert runner._upsert_entity(**item, register_required=True) == "sec:0000000002"
    asked.assert_called_once_with(["STATED"], [], candidates=["sec:0000000001", "sec:0000000002"],
                                  names=["VIAVI Solutions", "JDS Uniphase"])
    assert _items() == {"sec:0000000002": "Q28222763"}
