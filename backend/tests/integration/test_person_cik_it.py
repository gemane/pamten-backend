"""Person resolution by SEC CIK against a real database: a filer's many name
spellings collapse to one node, the CIK is stamped on the entry the SEC's
filings already made at the company, and a distinct filer (distinct CIK) never
merges — the father/son-safe key."""
import pytest

from app.scraper.graph_writer import _upsert_person_by_name

pytestmark = pytest.mark.integration


def test_same_cik_different_spellings_resolve_to_one_node(it_db):
    a = _upsert_person_by_name("Timothy D Cook", sec_cik="0001214156")
    b = _upsert_person_by_name("Cook Timothy D", sec_cik="0001214156")  # SEC last-first
    assert a == b, "the CIK collapses the spelling variants to one node"
    n = it_db.run_sql("SELECT count(*) AS n FROM Person WHERE sec_cik = '0001214156'")[0]["n"]
    assert n == 1


def test_cik_is_stamped_on_the_entry_made_without_one(it_db):
    from app.scraper.sec_writer import _upsert_role_sec
    it_db.run_command("CREATE (:Entity {id: 'brk', name: 'BERKSHIRE HATHAWAY INC', type: 'company'})")
    at = {"source_id": "sec-edgar", "company_id": "brk"}
    first = _upsert_person_by_name("Warren Buffett", **at)              # no CIK yet
    _upsert_role_sec(first, "brk", "Director", "sec-edgar")
    again = _upsert_person_by_name("Warren Buffett", sec_cik="0000315090", **at)
    # met again at the company, and re-keyed by the CIK it learned (node_ids.key_on_learning)
    assert again == "sec:0000315090" and first != again
    rows = it_db.run_sql("SELECT id, sec_cik FROM Person WHERE full_name = 'Warren Buffett'")
    assert [(r["id"], r["sec_cik"]) for r in rows] == [("sec:0000315090", "0000315090")], \
        "the CIK was filled in on the existing node, no second person"


def test_a_different_cik_is_a_different_person(it_db):
    # Same name, different CIK = father and son. They must NOT collapse.
    dad = _upsert_person_by_name("John Q Public", sec_cik="0000111111")
    son = _upsert_person_by_name("John Q Public", sec_cik="0000222222")
    assert dad != son, "distinct CIKs are distinct people, however identical the name"
    assert it_db.run_sql("SELECT count(*) AS n FROM Person "
                         "WHERE full_name = 'John Q Public'")[0]["n"] == 2
