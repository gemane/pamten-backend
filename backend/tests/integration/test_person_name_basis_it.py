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


def test_a_groups_newest_word_stands_only_among_equals(it_db):
    """A 13D group's newest statement may spell its party anew (item 349): that
    stands against a name as well grounded, not against the person's own document."""
    pid = _write(("Rachel de Oliveira Maia", "document"))

    def newest(name, basis):
        _upsert_person_by_name(name, source_id=SEC, sec_cik=CIK, name_basis=basis, party_id=pid)
        row = _read(it_db, pid)
        return row["name"], row["basis"]
    assert newest("Rachel Maia", "typed") == ("Rachel de Oliveira Maia", "document")
    assert newest("Rachel Maia", "document") == ("Rachel Maia", "document")          # shorter, and the newest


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


# ── two entries merged (findings item 399) ───────────────────────────────────

#: América Móvil's Patrick Slim Domit: one entry of the family's Schedule 13D, which types the name,
#: and one of a form that carries EDGAR's record, turned on the guess that a surname is one word
TYPED, TURNED = ("Patrick Slim Domit", "typed"), ("Domit Patrick Slim", "record")


def _entry(it_db, pid, name, basis=None, source=SEC, **props):
    from app.scraper.graph_writer import _person_search_text
    it_db.run_command("CREATE (:Person {id: $id, full_name: $name, name_basis: $basis, source_id: $source, "
                      "aliases: [], search_text: $text})",
                      {"id": pid, "name": name, "basis": basis, "source": source, "text": _person_search_text(name, None)})
    for k, v in props.items():
        it_db.run_command(f"MATCH (p:Person {{id: $id}}) SET p.{k} = $v", {"id": pid, "v": v})
    return pid


@pytest.mark.parametrize("kept, gone", [(TYPED, TURNED), (TURNED, TYPED)])
def test_two_entries_merged_stand_under_the_better_name_whichever_is_kept(it_db, kept, gone):
    from app.person_merge import merge_person_records
    _entry(it_db, "a", *kept)
    _entry(it_db, "b", *gone, sec_cik="0002117931")
    row = _read(it_db, merge_person_records("a", "b", reason="shared SEC CIK"))
    assert (row["name"], row["basis"], row["first"], row["last"]) == ("Patrick Slim Domit", "typed", "Patrick", "Slim Domit")
    assert row["aliases"] == ["Domit Patrick Slim"]
    assert row["search"] == "Patrick Slim Domit Domit Patrick Slim"         # found by either


@pytest.mark.parametrize("kept, gone", [("Noubar Afeyan", "Noubar B. Afeyan"), ("Noubar B. Afeyan", "Noubar Afeyan")])
def test_two_equally_grounded_names_by_the_writers_order(it_db, kept, gone):
    from app.person_merge import merge_person_records
    _entry(it_db, "a", kept, "typed")
    _entry(it_db, "b", gone, "typed")
    row = _read(it_db, merge_person_records("a", "b", reason="same name/alias, share a company"))
    assert (row["name"], row["aliases"]) == ("Noubar B. Afeyan", ["Noubar Afeyan"])


def test_the_entry_somebody_chose_keeps_its_name(it_db):
    # by hand, from the review list: who stays was a person's choice, and the name with it
    from app.models.person import PersonMergeRequest
    from app.routers.persons import merge_persons
    _entry(it_db, "a", *TURNED)
    _entry(it_db, "b", *TYPED)
    merge_persons(PersonMergeRequest(keep_id="a", dup_id="b"), _={"sub": "it", "role": "admin"})
    row = _read(it_db, "a")
    assert (row["name"], row["basis"], row["aliases"]) == (*TURNED, ["Patrick Slim Domit"])


@pytest.mark.parametrize("keep, dup, name", [
    # an item's label, brought by either of the two, and a register's own name
    ({"wikidata_id": "Q1", "source": "wikidata"}, {}, "Domit Patrick Slim"),
    ({"source": "ch-officers"}, {}, "Domit Patrick Slim"),
    ({}, {"wikidata_id": "Q1", "source": "wikidata"}, "Domit Patrick Slim"),
    ({}, {"source": "ch-officers"}, "Domit Patrick Slim"),
])
def test_only_between_two_entries_of_the_secs(it_db, keep, dup, name):
    from app.person_merge import merge_person_records
    _entry(it_db, "a", *TURNED, **keep)
    _entry(it_db, "b", *TYPED, **dup)
    row = _read(it_db, merge_person_records("a", "b", reason="same name/alias, share a company"))
    assert (row["name"], row["aliases"]) == (name, ["Patrick Slim Domit"])


def test_an_undo_brings_the_name_back(it_db):
    from app.person_merge import merge_person_records
    from app.routers.persons import merge_log, undo_merge
    user = {"sub": "it", "role": "admin"}
    _entry(it_db, "a", *TURNED)
    _entry(it_db, "b", *TYPED)
    before = _read(it_db, "a"), _read(it_db, "b")
    merge_person_records("a", "b", reason="same name/alias, share a company")
    assert _read(it_db, "a")["name"] == "Patrick Slim Domit"
    undo_merge(merge_log(limit=10, _=user)["entries"][0]["snapshot_id"], _=user)
    assert (_read(it_db, "a"), _read(it_db, "b")) == before


@pytest.mark.parametrize("written", list(itertools.permutations([("s-1", *TURNED), ("s-2", *TYPED)])))
def test_the_duplicate_check_keeps_the_same_entry_in_either_order(it_db, written):
    """Two entries as well connected, their names of one length: the database's order decided which stays,
    and with it the name."""
    from app.person_dedup import deduplicate_high_confidence
    from app.routers.persons import find_duplicate_persons
    from app.scraper.sec_writer import _upsert_role_sec
    it_db.run_command("CREATE (:Entity {id: 'amx', name: 'AMERICA MOVIL', type: 'company'})")
    for pid, name, basis in written:
        _upsert_role_sec(_entry(it_db, pid, name, basis), "amx", "Director", SEC)
    [group] = find_duplicate_persons(_={"role": "contributor"})["groups"]
    assert (group["confidence"], group["suggested_keep_id"]) == ("high", "s-2")      # the better grounded name
    assert [m["id"] for m in group["members"]] == ["s-2", "s-1"]                     # … is listed first
    assert not any("name_basis" in m or "match_keys" in m for m in group["members"])
    assert deduplicate_high_confidence(apply=True)["merged_count"] == 1
    row = _read(it_db, "s-2")
    assert (row["name"], row["basis"], row["aliases"]) == (*TYPED, ["Domit Patrick Slim"])


# ── a 13D's parties carry how their names were got ───────────────────────────

def _statement(day, *members, **filer):
    return {"investor_name": "Carlos Slim Helu", "investor_cik": "0000000901", "is_individual": True,
            "investor_name_basis": "typed", "form_type": "SCHEDULE 13D/A", "filing_type": "13D/A", "file_date": day,
            "stake_percent": None, "bloc_percent": 51.0, "ownership_type": "unknown",
            "source_url": "https://www.sec.gov/x-index.htm",
            "group_members": [{"name": n, "name_basis": b, "cik": c, "source": "xml", "type_code": "IN"} for n, b, c in members],
            **filer}


def test_a_groups_member_is_written_with_the_grounds_of_the_name(it_db):
    from app.scraper.ownership_filings import _write_ownership_filings
    it_db.run_command("CREATE (:Entity {id: 'amx', name: 'AMERICA MOVIL', type: 'company'})")
    # the form that names them by EDGAR's record is read first
    _write(TURNED, cik="0002117931")
    _write_ownership_filings("amx", "AMERICA MOVIL", [_statement(
        "2026-12-01", (*TYPED, "0002117931"), ("Marco Slim Domit", "typed", None))], SEC, [])
    named = {r["n"]: r["b"] for r in it_db.run_command("MATCH (p:Person) RETURN p.full_name AS n, p.name_basis AS b")}
    assert named == {"Carlos Slim Helu": "typed", "Patrick Slim Domit": "typed", "Marco Slim Domit": "typed"}


def test_a_party_of_an_older_statement_too(it_db):
    from app.scraper.ownership_filings import _write_ownership_filings, write_older_group_statement
    it_db.run_command("CREATE (:Entity {id: 'amx', name: 'AMERICA MOVIL', type: 'company'})")
    _write_ownership_filings("amx", "AMERICA MOVIL", [_statement("2026-12-01", ("Marco Slim Domit", "typed", None))], SEC, [])
    [g] = it_db.run_command("MATCH (g:VotingGroup) RETURN g.id AS id")
    _write(TURNED, cik="0002117931")
    write_older_group_statement(g["id"], "amx", _statement("2025-12-01", (*TYPED, "0002117931")), SEC)
    row = _read(it_db, "sec:0002117931")
    assert (row["name"], row["basis"], row["aliases"]) == (*TYPED, ["Domit Patrick Slim"])
