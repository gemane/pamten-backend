"""Which company a name stands for when several bear it, against a real
ArcadeDB (findings item 410).

Infosys lists "Infy Consulting Company Ltd" with a place the reader did not
know. Two companies have the name key "infy consulting": INFY CONSULTING
COMPANY LIMITED of the British register and a Dutch B.V. of the same list. The
writer took the first the database answered with, and which one that was
changed from rebuild to rebuild."""
import itertools

import pytest

from app.database import db
from app.scraper import graph_writer
from app.scraper.mapper import normalize_entity_name

pytestmark = pytest.mark.integration

LTD = {"id": "lei:254900CW31RVXO73W158", "name": "INFY CONSULTING COMPANY LIMITED", "country": "GB",
       "lei_id": "254900CW31RVXO73W158"}
BV = {"id": "4a9155db-55f5-400a-b168-3c09d7e296da", "name": "Infy Consulting B.V.", "country": "NL"}
GMBH = {"id": "0c1b6a52-0000-4000-8000-000000000001", "name": "Infy Consulting GmbH", "country": "DE"}


def _write(it_db, *companies):
    for c in companies:
        props = {"type": "company", "search_text": c["name"], "name_normalized": normalize_entity_name(c["name"]), **c}
        it_db.run_command("CREATE (:Entity {" + ", ".join(f"{k}: ${k}" for k in props) + "})", props)


def _who(name, country=None):
    with db.get_session() as session:
        return graph_writer._candidates_by_name(session, name, normalize_entity_name(name), country)


@pytest.mark.parametrize("order", list(itertools.permutations((LTD, BV, GMBH))))
def test_the_company_of_the_rows_legal_form_is_the_first_however_they_were_written(it_db, order):
    _write(it_db, *order)
    # … the rest by name, not by country or id
    assert _who("Infy Consulting Company Ltd") == [LTD["id"], BV["id"], GMBH["id"]]
    # the British one is out: a register's company of another form (item 87)
    assert _who("Infy Consulting BV") == [BV["id"], GMBH["id"]]


def test_the_one_a_register_knows_comes_before_a_mere_name(it_db):
    known = {"id": "lei:529900T8BM49AURSDO55", "name": "Infy Consulting S.A.", "lei_id": "529900T8BM49AURSDO55"}
    _write(it_db, BV, GMBH, known)
    assert _who("Infy Consulting") == [known["id"], BV["id"], GMBH["id"]]


def test_the_form_counts_in_every_name_the_register_gives(it_db):
    plain, named = ({"id": f"lei:{lei}", "name": "Infy Consulting", "lei_id": lei}
                    for lei in ("254900CW31RVXO73W158", "529900T8BM49AURSDO55"))
    _write(it_db, plain, {**named, "other_names": ["Infy Consulting Company Limited"]})
    assert _who("Infy Consulting Company Ltd") == [named["id"], plain["id"]]


@pytest.mark.parametrize("turned", [False, True])
def test_one_name_in_three_countries_is_answered_in_one_order(it_db, turned):
    # Perfect Corp.'s Japanese, US and French companies, and a second US one: by country, then by id
    perfect = [{"id": f"0000000{n}-0000-4000-8000-000000000000", "name": "Perfect Corp.", "country": c}
               for n, c in enumerate(("US", "JP", "FR", "US"), 1)]
    _write(it_db, *(perfect[::-1] if turned else perfect))
    us, jp, fr, us2 = (p["id"] for p in perfect)
    assert _who("Perfect Corp.") == [fr, jp, us, us2]
    assert _who("Perfect Corp", "JP") == [jp]


def test_the_right_one_of_a_dozen_is_found(it_db):
    others = [{"id": f"lei:{n:020d}", "name": f"Lennar Title {form}", "lei_id": f"{n:020d}"} for n, form in enumerate(
        ("AG", "GmbH", "S.A.", "B.V.", "N.V.", "Ltd", "PLC", "Inc.", "Corp.", "LP", "LLP"), 1)]
    assert {normalize_entity_name(c["name"]) for c in others} == {"lennar title"}
    last = {"id": "sec:0001999999", "name": "LENNAR TITLE LLC", "sec_cik": "0001999999"}
    _write(it_db, *others, last)
    assert _who("Lennar Title, LLC") == [last["id"]]


@pytest.mark.parametrize("turned", [False, True])
def test_companies_found_by_another_name_come_in_one_order(it_db, turned):
    twins = [{"id": f"lei:{n:020d}", "name": name, "lei_id": f"{n:020d}", "country": "KR", "name_normalized": f"x{n}",
              "other_names": ["APPLE KOREA LIMITED"], "search_text": f"{name} APPLE KOREA LIMITED"}
             for n, name in enumerate(("애플코리아 유한회사", "애플코리아홀딩스 유한회사"), 1)]
    _write(it_db, *(twins[::-1] if turned else twins))
    assert _who("Apple Korea Ltd") == _who("Apple Korea Ltd", "KR") == [t["id"] for t in twins]
