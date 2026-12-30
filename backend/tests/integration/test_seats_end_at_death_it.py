"""Real-ArcadeDB: a seat ends no later than its holder's death, a departure
is cited beside the appointment, and a re-read keeps the end
(app.roles, app.claims, 2026-10-25).

Skipped unless ARCADEDB_IT_URL is set — see conftest.py.
"""
import pytest

pytestmark = pytest.mark.integration


def _seats(it_db, pid):
    return {r["role"]: r for r in it_db.run_sql(
        "SELECT role, since, until, until_reason, until_source_url FROM HAS_ROLE WHERE @out.id = :p", {"p": pid})}


def test_a_death_date_closes_the_open_seats_but_not_the_founders(it_db):
    from app.scraper.runner import _upsert_entity, _upsert_person
    from app.scraper.graph_writer import _upsert_role

    pid = _upsert_person("Paul Allen", None, "", "Q27", source_id="wikidata")
    ms = _upsert_entity("Microsoft", None, None, "", "Q2283", source_id="wikidata")
    _upsert_role(pid, ms, "Founder", "wikidata", source_url="w")
    _upsert_role(pid, ms, "Board Member", "wikidata", since="1990-01-01", source_url="w")
    _upsert_role(pid, ms, "Chairman", "wikidata", since="2019-06-01", source_url="w")     # dated after the death
    assert all(s["until"] is None for s in _seats(it_db, pid).values())

    _upsert_person("Paul Allen", None, "", "Q27", death_date="2018-10-15", source_id="wikidata")   # the death arrives
    seats = _seats(it_db, pid)
    assert seats["Board Member"]["until"] == "2018-10-15"
    assert seats["Board Member"]["until_reason"] == "death"
    assert seats["Board Member"]["until_source_url"] == "https://www.wikidata.org/wiki/Q27"
    assert seats["Founder"]["until"] is None and seats["Chairman"]["until"] is None
    # the source's claim is left as stated: it named no end
    claim = it_db.run_sql("SELECT until FROM Claim WHERE kind = 'role' AND from_id = :p AND role = 'Board Member'",
                          {"p": pid})[0]
    assert claim["until"] is None


def test_a_year_of_death_ends_a_seat_that_began_in_it(it_db):
    """Of Thomas Murphy's death Wikidata states the year alone, 2022: a seat
    taken that March is not "after the death" (findings item 372)."""
    from app.scraper.runner import _upsert_entity, _upsert_person
    from app.scraper.graph_writer import _upsert_role

    pid = _upsert_person("Ann Example", None, "", "Q28", source_id="wikidata")
    co = _upsert_entity("Example Corp", None, None, "", "Q29", source_id="wikidata")
    for role, since in (("Board Member", "2022-03-01"), ("Chairman", "2023-01-01"), ("CEO", "2021-00-00")):
        _upsert_role(pid, co, role, "wikidata", since=since, source_url="w")
    _upsert_person("Ann Example", None, "", "Q28", death_date="2022-00-00", source_id="wikidata")
    assert {role: s["until"] for role, s in _seats(it_db, pid).items()} == \
        {"Board Member": "2022-00-00", "CEO": "2022-00-00", "Chairman": None}


def test_a_seat_opened_for_someone_already_dead_ends_at_once(it_db):
    from app.scraper.runner import _upsert_person
    from app.scraper.sec_writer import _upsert_role_sec

    pid = _upsert_person("Sidney Harman", None, "", "Q1585", death_date="2011-04-12", source_id="wikidata")
    it_db.run_command("CREATE (:Entity {id:'harman', name:'Harman', name_normalized:'harman'})")
    _upsert_role_sec(pid, "harman", "Director", "sec-edgar", source_url="u4", source_date="2010-02-01",
                     filing_type="Form 4", read_from="field")
    seat = _seats(it_db, pid)["Director"]
    assert (seat["until"], seat["until_reason"]) == ("2011-04-12", "death")


def test_a_re_read_keeps_the_end_and_a_new_spell_replaces_it(it_db):
    from app.claims import record_claim
    from app.scraper.sec_writer import _close_role_sec, _upsert_role_sec

    it_db.run_command("CREATE (:Person {id:'tc', full_name:'Tim Cook'})")
    it_db.run_command("CREATE (:Entity {id:'ap', name:'Apple', name_normalized:'apple'})")
    _upsert_role_sec("tc", "ap", "CEO", "sec-edgar", source_url="u4", source_date="2026-07-01",
                     filing_type="Form 4", read_from="field")
    _close_role_sec("tc", "ap", "2026-09-01", role="CEO", source_id="sec-edgar", source_url="u8k",
                    source_date="2026-09-02", filing_type="8-K", read_from="narrative")
    q = "SELECT until, until_source_url, until_read_from, source_url, filing_type FROM Claim WHERE kind = 'role' AND from_id = 'tc'"
    (claim,) = it_db.run_sql(q)
    assert (claim["until"], claim["until_source_url"], claim["until_read_from"]) == ("2026-09-01", "u8k", "narrative")
    assert (claim["source_url"], claim["filing_type"]) == ("u4", "Form 4")

    # an older Form 4 re-read: no end, no start — the departure stands
    _upsert_role_sec("tc", "ap", "CEO", "sec-edgar", source_url="u4", source_date="2026-07-01",
                     filing_type="Form 4", read_from="field")
    (claim,) = it_db.run_sql(q)
    assert claim["until"] == "2026-09-01" and claim["until_source_url"] == "u8k"

    # a new spell — a different start — replaces the end
    record_claim(kind="role", from_id="tc", to_id="ap", source_id="sec-edgar", role="CEO", since="2027-01-10",
                 source_url="u4b", credibility_score=98)
    (claim,) = it_db.run_sql(q)
    assert claim["until"] is None and claim["until_source_url"] is None


def test_wikidata_cites_its_own_item_for_an_end_it_states(it_db):
    from app.scraper.graph_writer import _upsert_role

    it_db.run_command("CREATE (:Person {id:'sj', full_name:'Steve Jobs'})")
    it_db.run_command("CREATE (:Entity {id:'ap', name:'Apple', name_normalized:'apple'})")
    _upsert_role("sj", "ap", "CEO", "wikidata", since="1997-09-16", source_url="https://www.wikidata.org/wiki/Q312")
    _upsert_role("sj", "ap", "CEO", "wikidata", since="1997-09-16", until="2011-08-24",
                 source_url="https://www.wikidata.org/wiki/Q312")
    seat = _seats(it_db, "sj")["CEO"]
    assert (seat["until"], seat["until_source_url"]) == ("2011-08-24", "https://www.wikidata.org/wiki/Q312")


# ── a date of death that comes with a merge (findings item 449) ──────────────


def _an_open_seat_and_a_date_of_death(it_db):
    """The SEC's entry holds the seats, Wikidata's the date of death."""
    it_db.run_command("CREATE (:Entity {id:'co', name:'Example Corp', name_normalized:'example'})")
    it_db.run_command("CREATE (:Person {id:'sec:0000000001', full_name:'Jane Example', sec_cik:'0000000001', source_id:'sec-edgar'})")
    it_db.run_command("CREATE (:Person {id:'wd:Q30', full_name:'Jane Example', wikidata_id:'Q30', death_date:'2024-11-19', "
                      "source_id:'wikidata'})")
    for role, since in (("CTO", "2020-03-01"), ("Co-Founder", None), ("Director", "2025-02-01")):   # the last is dated after the death
        it_db.run_command("MATCH (p:Person {id:'sec:0000000001'}), (e:Entity {id:'co'}) "
                          "CREATE (p)-[:HAS_ROLE {role:$role, since:$since, source_id:'sec-edgar'}]->(e)", {"role": role, "since": since})


@pytest.mark.parametrize("keep, dup", [("wd:Q30", "sec:0000000001"), ("sec:0000000001", "wd:Q30")])
def test_a_merge_that_brings_the_date_of_death_ends_the_open_seats(it_db, keep, dup):
    from app.person_merge import merge_person_records

    _an_open_seat_and_a_date_of_death(it_db)
    kept = merge_person_records(keep, dup)
    seats = _seats(it_db, kept)
    assert {role: s["until"] for role, s in seats.items()} == {"CTO": "2024-11-19", "Co-Founder": None, "Director": None}
    assert (seats["CTO"]["until_reason"], seats["CTO"]["until_source_url"]) == ("death", "https://www.wikidata.org/wiki/Q30")


def test_a_merge_of_two_living_people_ends_no_seat(it_db):
    from app.person_merge import merge_person_records

    _an_open_seat_and_a_date_of_death(it_db)
    it_db.run_sql("UPDATE Person REMOVE death_date WHERE id = 'wd:Q30'")
    kept = merge_person_records("wd:Q30", "sec:0000000001")
    assert [s["until"] for s in _seats(it_db, kept).values()] == [None] * 3


def test_a_date_of_death_a_contributor_writes_ends_the_open_seats(it_db):
    from app.models.person import PersonCreate
    from app.routers.persons import update_person

    _an_open_seat_and_a_date_of_death(it_db)
    who = "sec:0000000001"
    update_person(who, PersonCreate(first_name="Jane", last_name="Example"), _={"role": "contributor"})
    assert _seats(it_db, who)["CTO"]["until"] is None
    update_person(who, PersonCreate(first_name="Jane", last_name="Example", death_date="2024-11-19"), _={"role": "contributor"})
    assert (_seats(it_db, who)["CTO"]["until"], _seats(it_db, who)["CTO"]["until_reason"]) == ("2024-11-19", "death")


def test_the_seats_follow_a_date_of_death_that_was_wrong(it_db):
    """Corrected by hand, and cleared: a false report of somebody who lives."""
    from app.models.person import PersonCreate
    from app.routers.persons import update_person

    _an_open_seat_and_a_date_of_death(it_db)
    who = "sec:0000000001"
    it_db.run_command("MATCH (p:Person {id:$who}), (e:Entity {id:'co'}) CREATE (p)-[:HAS_ROLE {role:'CFO', since:'2015-01-01', "
                      "until:'2019-12-31', source_id:'sec-edgar'}]->(e)", {"who": who})       # an end the source stated
    before = _seats(it_db, who)

    def edited(**date):
        update_person(who, PersonCreate(first_name="Jane", last_name="Example", **date), _={"role": "contributor"})
        return {role: s["until"] for role, s in _seats(it_db, who).items()}
    stated = {"CFO": "2019-12-31", "Co-Founder": None}
    assert edited(death_date="2024-11-19") == {**stated, "CTO": "2024-11-19", "Director": None}
    assert edited(death_date="2025-11-19") == {**stated, "CTO": "2025-11-19", "Director": "2025-11-19"}
    assert edited(death_date="2024-11-19") == {**stated, "CTO": "2024-11-19", "Director": None}
    edited()
    assert _seats(it_db, who) == before
