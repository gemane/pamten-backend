"""A person keeps the best-grounded name of all the filings read (findings
item 238): the first filing's name used to stay for good, so Rachel de Oliveira
Maia stood as "Maia Rachel de Oliveira" — EDGAR's record, turned on a guess —
because Vale's form, signed by an attorney, was read before the one she signed
herself. Against a real ArcadeDB, through the person's writer, in both orders."""
import itertools

import pytest

from app.scraper.graph_writer import _upsert_person_by_name

pytestmark = pytest.mark.integration

SEC = "sec-edgar"
CIK = "0002119893"


def _read(it_db, pid):
    [row] = it_db.run_command(f"MATCH (p:Person {{id: '{pid}'}}) RETURN p.full_name AS name, p.name_basis AS basis, "
                              "p.aliases AS aliases, p.search_text AS search, p.first_name AS first, p.last_name AS last")
    return row


def _write(*forms, source=SEC, cik=CIK, company=None):
    return [_upsert_person_by_name(name, source_id=source, sec_cik=cik, name_basis=basis, company_id=company)
            for name, basis in forms][-1]


def _at_a_company(it_db, name, basis=None):
    """The SEC's entry for a name without a number, with the seat its form states."""
    from app.scraper.sec_writer import _upsert_role_sec
    it_db.run_command("CREATE (:Entity {id: 'pbr', name: 'PETROBRAS', type: 'company'})")
    pid = _write((name, basis), cik=None, company="pbr")
    _upsert_role_sec(pid, "pbr", "Director", SEC)
    return pid


MAIA = [("Maia Rachel de Oliveira", "record"), ("Rachel de Oliveira Maia", "document")]


@pytest.mark.parametrize("forms", list(itertools.permutations(MAIA)))
def test_the_name_her_own_form_spells_wins_whichever_is_read_first(it_db, forms):
    row = _read(it_db, _write(*forms))
    assert (row["name"], row["basis"]) == ("Rachel de Oliveira Maia", "document")
    assert row["aliases"] == ["Maia Rachel de Oliveira"]                # the other stays findable
    assert row["search"] == "Rachel de Oliveira Maia Maia Rachel de Oliveira"
    assert (row["first"], row["last"]) == ("Rachel", "de Oliveira Maia") or row["first"] == "Rachel"
    assert it_db.run_sql("SELECT count(*) AS n FROM Person")[0]["n"] == 1


@pytest.mark.parametrize("forms, name, alias", [
    # a document's order of the record's words beats the record's own turn, and loses to a spelling
    ([("Souza Maia Ana Teixeira de", "record"), ("Ana Teixeira de Souza Maia", "order")],
     "Ana Teixeira de Souza Maia", "Souza Maia Ana Teixeira de"),
    ([("Ana Teixeira de Souza Maia", "order"), ("Ana T. de Souza Maia", "document")],
     "Ana T. de Souza Maia", "Ana Teixeira de Souza Maia"),
    # two spellings on equal grounds: a fixed order, not the first read — the longer, then the later
    ([("Neil D Hunt", "document"), ("Neil D. Hunt", "document")], "Neil D. Hunt", "Neil D Hunt"),
    ([("Wm. H. Gates", "document"), ("William H. Gates", "document")], "William H. Gates", "Wm. H. Gates"),
    ([("Sylvia Couto Dos Anjos", "document"), ("Sylvia Couto dos Anjos", "document")],
     "Sylvia Couto dos Anjos", "Sylvia Couto Dos Anjos"),
    # a name no reader graded (a 13D group's member block) stands with the record's turn
    ([("Feld Peter", None), ("Peter A Feld", "record")], "Peter A Feld", "Feld Peter"),
])
def test_two_names_are_compared_the_same_way_in_either_order(it_db, forms, name, alias):
    for i, order in enumerate((forms, forms[::-1])):
        cik = f"000000000{i + 1}"
        row = _read(it_db, _write(*order, cik=cik))
        assert (row["name"], row["aliases"]) == (name, [alias]), order


def test_the_same_name_on_better_grounds_raises_the_basis_only(it_db):
    pid = _write(("Eddy W. Hartenstein", "record"), ("Eddy W. Hartenstein", "document"), ("Eddy W. Hartenstein", "record"))
    row = _read(it_db, pid)
    assert (row["name"], row["basis"], row["aliases"]) == ("Eddy W. Hartenstein", "document", [])


def test_a_person_found_by_the_very_name_gets_its_better_grounds(it_db):
    # met at the company by the name (no CIK on the node yet), the CIK stamped: the grounds follow,
    # so a later form's turn of the record does not take the name back
    _at_a_company(it_db, "Rachel de Oliveira Maia", "record")
    pid = _write(("Rachel de Oliveira Maia", "document"), ("Maia Rachel de Oliveira", "record"), company="pbr")
    assert it_db.run_sql("SELECT count(*) AS n FROM Person")[0]["n"] == 1
    row = _read(it_db, pid)
    assert (row["name"], row["basis"]) == ("Rachel de Oliveira Maia", "document")


def test_a_person_with_a_wikidata_item_keeps_the_items_label(it_db):
    # findings item 279: the label is the name on every path
    it_db.run_command(f"CREATE (:Person {{id: 'sec:{CIK}', full_name: 'Steve Burke', sec_cik: '{CIK}', "
                      f"wikidata_id: 'Q7612044', source_id: '{SEC}', aliases: []}})")
    row = _read(it_db, _write(("Stephen B. Burke", "document")))
    assert (row["name"], row["aliases"]) == ("Steve Burke", [])


def test_another_registers_person_keeps_the_registers_name(it_db):
    it_db.run_command(f"CREATE (:Person {{id: 'choff:abc', full_name: 'Nelson PELTZ', sec_cik: '{CIK}', "
                      "source_id: 'ch-officers', aliases: []})")
    assert _write(("Nelson Peltz", "document")) == "choff:abc"
    assert _read(it_db, "choff:abc")["name"] == "Nelson PELTZ"


def test_a_two_word_name_met_in_the_other_order_is_left(it_db):
    # no hard id says the two are one name's two orders: matched as before, not renamed
    first = _at_a_company(it_db, "Brin Sergey")
    again = _write(("Sergey Brin", "document"), cik=None, company="pbr")
    assert again == first and _read(it_db, first)["name"] == "Brin Sergey"


def test_a_new_person_is_written_with_the_basis_of_the_name(it_db):
    row = _read(it_db, _write(("Rachel de Oliveira Maia", "document")))
    assert (row["name"], row["basis"], row["aliases"]) == ("Rachel de Oliveira Maia", "document", [])
    from app.db.schema import undeclared_properties
    assert undeclared_properties() == {}                     # the basis is a declared property (item 284)
