"""Whose a person is once the register's id is on them (findings item 279):
`source_id` said who wrote first, which is the order of the scrapes — Elon Musk
was `sec-edgar` in one rebuild and `wikidata` in the next. With an SEC CIK on
the node the register is the source; the name stays the Wikidata item's label.
Against a real ArcadeDB, through the stamp and the merge."""
import pytest

pytestmark = pytest.mark.integration


def _person(it_db, pid, name, source, **extra):
    props = "".join(f", {k}: '{v}'" for k, v in extra.items())
    it_db.run_command(f"CREATE (:Person {{id: '{pid}', full_name: '{name}', source_id: '{source}', aliases: []{props}}})")


def _read(it_db, pid):
    [row] = it_db.run_command(f"MATCH (p:Person {{id: '{pid}'}}) RETURN p.full_name AS name, p.source_id AS source, "
                              "p.sec_cik AS cik, p.wikidata_id AS qid, p.aliases AS aliases")
    return row


def _stamp(pid, cik):
    from app.database import db
    from app.scraper.graph_writer import _stamp_person_cik
    with db.get_session() as session:
        return _stamp_person_cik(session, pid, cik)


def test_a_wikidata_person_stamped_with_a_cik_is_the_registers(it_db):
    _person(it_db, "wd:Q32374551", "Ed Bastian", "wikidata", wikidata_id="Q32374551")
    assert _stamp("wd:Q32374551", "1289878") == "sec:0001289878"
    row = _read(it_db, "sec:0001289878")
    assert (row["source"], row["cik"], row["qid"]) == ("sec-edgar", "0001289878", "Q32374551")
    assert row["name"] == "Ed Bastian"                                  # the item's label stays


def test_a_stamp_without_a_cik_changes_nothing(it_db):
    _person(it_db, "wd:Q1", "Ada Lovelace", "wikidata", wikidata_id="Q1")
    assert _stamp("wd:Q1", None) == "wd:Q1"
    assert _read(it_db, "wd:Q1")["source"] == "wikidata"


def test_another_registers_person_keeps_its_source(it_db):
    _person(it_db, "choff:abc", "Nelson Peltz", "ch-officers")
    assert _stamp("choff:abc", "1345471") == "sec:0001345471"        # the id is the CIK's (item 446), the source is not
    row = _read(it_db, "sec:0001345471")
    assert (row["source"], row["cik"]) == ("ch-officers", "0001345471")


def test_a_person_the_register_wrote_first_stays_the_registers(it_db):
    _person(it_db, "sec:0001494730", "Elon Musk", "sec-edgar", sec_cik="0001494730")
    _stamp("sec:0001494730", "1494730")
    assert _read(it_db, "sec:0001494730")["source"] == "sec-edgar"


def test_a_wikidata_survivor_that_takes_its_twins_cik_is_the_registers(it_db):
    # the dedup keeps the Wikidata node on purpose: its label is the name, EDGAR's an alias
    from app.person_merge import merge_person_records
    _person(it_db, "wd:Q317521", "Elon Musk", "wikidata", wikidata_id="Q317521")
    _person(it_db, "sec:0001494730", "Elon R. Musk", "sec-edgar", sec_cik="0001494730")
    assert merge_person_records("wd:Q317521", "sec:0001494730") == "sec:0001494730"
    row = _read(it_db, "sec:0001494730")
    assert (row["name"], row["source"], row["qid"]) == ("Elon Musk", "sec-edgar", "Q317521")
    assert row["aliases"] == ["Elon R. Musk"]


def test_whichever_of_the_two_was_written_first(it_db):
    # the other order: the register's person is kept and takes the item
    from app.person_merge import merge_person_records
    _person(it_db, "sec:0001494730", "Elon R. Musk", "sec-edgar", sec_cik="0001494730")
    _person(it_db, "wd:Q317521", "Elon Musk", "wikidata", wikidata_id="Q317521")
    assert merge_person_records("sec:0001494730", "wd:Q317521") == "sec:0001494730"
    assert _read(it_db, "sec:0001494730")["source"] == "sec-edgar"


def test_a_merge_without_a_cik_leaves_the_source(it_db):
    from app.person_merge import merge_person_records
    _person(it_db, "wd:Q7", "Grace Hopper", "wikidata", wikidata_id="Q7")
    _person(it_db, "chpsc:x", "Grace M. Hopper", "uk-psc")
    survivor = merge_person_records("wd:Q7", "chpsc:x")
    assert _read(it_db, survivor)["source"] == "wikidata"


def test_an_undone_merge_gives_each_its_source_back(it_db):
    from app.routers.persons import merge_log, undo_merge
    from app.person_merge import merge_person_records
    user = {"sub": "it", "role": "admin"}
    _person(it_db, "wd:Q317521", "Elon Musk", "wikidata", wikidata_id="Q317521")
    _person(it_db, "sec:0001494730", "Elon R. Musk", "sec-edgar", sec_cik="0001494730")
    merge_person_records("wd:Q317521", "sec:0001494730")
    undo_merge(merge_log(limit=10, _=user)["entries"][0]["snapshot_id"], _=user)
    assert _read(it_db, "wd:Q317521")["source"] == "wikidata"
    assert _read(it_db, "sec:0001494730")["source"] == "sec-edgar"
