"""Companies House officers against a real ArcadeDB: the serving officers of a
UK company become persons (`choff:{id}`) and seats, a company holding a seat
and a resigned officer are left out, and a resignation the register states
later ends the seat a previous run wrote."""
from unittest.mock import patch

import pytest

from app.config import settings
from app.scraper import ch_officers as ch

pytestmark = pytest.mark.integration

CO = "gb-coh:08415302"


def _item(oid, name, role="director", appointed="2014-10-16", **over):
    item = {"name": name, "officer_role": role, "appointed_on": appointed,
            "date_of_birth": {"month": 10, "year": 1979}, "nationality": "British",
            "address": {"postal_code": "EX1 1AA"}, "country_of_residence": "England",
            "links": {"officer": {"appointments": f"/officers/{oid}/appointments"}}}
    item.update(over)
    return item


ITEMS = [
    _item("jane", "SMITH, Jane Mary", nationality="British,American"),
    _item("omar", "KHAN, Omar", role="llp-member", appointed="2019-01-02", nationality=None),
    _item("gone", "OLD, Peter", resigned_on="2018-06-30"),                    # left before the first run
    _item("firm", "PRISM COSEC LIMITED", role="corporate-secretary"),
    _item("sec", "EARLEY, James Oliver", role="secretary"),                   # no secretaries (item 148)
]


@pytest.fixture(autouse=True)
def _key():
    with patch.object(settings, "COMPANIES_HOUSE_API_KEY", "k"):
        yield


def _seed(it_db):
    it_db.run_command(f"CREATE (:Entity {{id: '{CO}', name: 'Example Trading Limited', type: 'company', "
                      "name_normalized: 'example trading', companies_house_id: '08415302'})")
    it_db.run_command("CREATE (:Entity {id: 'lei:us', name: 'No Number Inc', type: 'company', name_normalized: 'no number'})")


def _run(items, **kw):
    with patch.object(ch, "fetch_officers", return_value=items) as fetch:
        out = ch.run_ch_officers(**kw)
    return out, [c.args[1] for c in fetch.call_args_list]


def _seats(it_db):
    return {(r["pid"], r["role"]): r for r in it_db.run_command(
        f"MATCH (p:Person)-[r:HAS_ROLE]->(e:Entity {{id: '{CO}'}}) RETURN p.id AS pid, r.role AS role, "
        "r.since AS since, r.until AS until, r.source_id AS sid, r.source_url AS url, r.read_from AS rf")}


def test_serving_officers_become_persons_and_seats(it_db):
    _seed(it_db)
    out, asked = _run(ITEMS)
    assert asked == ["08415302"]                     # only the company with a number
    assert (out["status"], out["read"], out["written"], out["resigned"], out["corporate"], out["ended"]) == \
        ("ok", 1, 2, 1, 1, 0)
    seats = _seats(it_db)
    assert set(seats) == {("choff:jane", "Director"), ("choff:omar", "LLP Member")}
    jane = seats[("choff:jane", "Director")]
    assert (str(jane["since"])[:10], jane["until"], jane["sid"], jane["rf"]) == ("2014-10-16", None, "ch-officers", "field")
    assert jane["url"] == "https://find-and-update.company-information.service.gov.uk/company/08415302/officers"
    people = {r["id"]: r for r in it_db.run_command(
        "MATCH (p:Person) RETURN p.id AS id, p.full_name AS full, p.first_name AS first, p.last_name AS last, "
        "p.birth_date AS birth, p.nationalities AS nat, p.source_id AS sid")}
    assert set(people) == {"choff:jane", "choff:omar"}            # nobody for the resigned, the firm, the secretary
    assert out["secretaries"] == 1
    assert people["choff:jane"] == {"id": "choff:jane", "full": "Jane Mary Smith", "first": "Jane Mary",
                                    "last": "Smith", "birth": "1979-10", "nat": ["GB", "US"], "sid": "ch-officers"}
    assert people["choff:omar"]["nat"] is None       # no nationality: no field, never an empty list
    assert it_db.run_command("MATCH (e:Entity) RETURN count(e) AS n")[0]["n"] == 2
    claims = it_db.run_command(f"MATCH (c:Claim) WHERE c.to_id = '{CO}' RETURN c.kind AS kind, c.role AS role")
    assert sorted(c["role"] for c in claims) == ["Director", "LLP Member"]
    run = it_db.run_command("MATCH (r:ScrapeRun) RETURN r.source AS s, r.status AS st, r.total AS n")
    assert [(r["s"], r["st"], r["n"]) for r in run] == [("ch-officers", "ok", 2)]


def test_a_second_run_writes_no_second_seat(it_db):
    _seed(it_db)
    _run(ITEMS)
    _run(ITEMS)
    assert len(_seats(it_db)) == 2
    assert it_db.run_command("MATCH (p:Person) RETURN count(p) AS n")[0]["n"] == 2


def test_a_resignation_stated_later_ends_the_seat_on_its_day(it_db):
    _seed(it_db)
    _run(ITEMS)
    later = [_item("jane", "SMITH, Jane Mary", resigned_on="2026-09-30"), *ITEMS[1:]]
    out, _ = _run(later)
    seats = _seats(it_db)
    assert str(seats[("choff:jane", "Director")]["until"])[:10] == "2026-09-30"
    assert seats[("choff:omar", "LLP Member")]["until"] is None
    assert (out["ended"], out["written"]) == (1, 1)
    # the next run finds nothing left to end
    assert _run(later)[0]["ended"] == 0


def test_a_person_another_source_already_ended_or_merged_is_followed(it_db):
    """The officer's node was merged into a Wikidata person: the seat and the
    later resignation land on the survivor, no `choff:` twin is created."""
    from app.merged_ids import record_merge_sql
    _seed(it_db)
    _run(ITEMS)
    it_db.run_command("CREATE (:Person {id: 'wd:Q1', full_name: 'Jane Smith'})")
    it_db.run_command(f"MATCH (p:Person {{id: 'choff:jane'}})-[r:HAS_ROLE]->(e:Entity {{id: '{CO}'}}), "
                      "(q:Person {id: 'wd:Q1'}) CREATE (q)-[:HAS_ROLE {role: r.role, since: r.since, "
                      "source_id: r.source_id, source_url: r.source_url}]->(e)")
    it_db.run_command("MATCH (p:Person {id: 'choff:jane'}) DETACH DELETE p")
    record_merge_sql("choff:jane", "wd:Q1", "Person")
    _run(ITEMS)
    assert it_db.run_command("MATCH (p:Person {id: 'choff:jane'}) RETURN count(p) AS n")[0]["n"] == 0
    assert ("wd:Q1", "Director") in _seats(it_db) and len(_seats(it_db)) == 2
    _run([_item("jane", "SMITH, Jane Mary", resigned_on="2026-09-30"), *ITEMS[1:]])
    assert str(_seats(it_db)[("wd:Q1", "Director")]["until"])[:10] == "2026-09-30"


def test_an_officer_with_five_numbers_keeps_the_accent_and_is_found_again(it_db):
    """Findings item 446: Companies House holds one director under five numbers,
    one company each, and one of them is typed without the ø. The duplicate
    check joins the five; which name stood was settled by the alphabet, where
    an 'o' comes before an 'ø'."""
    from app.person_dedup import deduplicate_high_confidence
    typed = {"08415301": ("a", "EXAMPLE, Soren"), "08415302": ("b", "EXAMPLE, Søren"), "08415303": ("c", "EXAMPLE, Søren"),
             "08415304": ("d", "EXAMPLE, Søren"), "08415305": ("e", "EXAMPLE, Søren")}
    for n in typed:
        it_db.run_command(f"CREATE (:Entity {{id: 'gb-coh:{n}', name: 'Example {n} Limited', type: 'company', "
                          f"name_normalized: 'example {n}', companies_house_id: '{n}'}})")

    def run():
        with patch.object(ch, "fetch_officers", side_effect=lambda _client, n, *a, **k: [_item(*typed[n])]):
            return ch.run_ch_officers()

    def people():
        return [(r["id"], r["n"], r["a"]) for r in it_db.run_command(
            "MATCH (p:Person) RETURN p.id AS id, p.full_name AS n, p.aliases AS a")]
    assert run()["written"] == 5 and len(people()) == 5
    assert deduplicate_high_confidence(apply=True)["merged_count"] == 4
    assert people() == [("choff:b", "Søren Example", ["Soren Example"])]
    # the next run finds the person under every number and leaves the name
    run()
    assert people() == [("choff:b", "Søren Example", ["Soren Example"])]
    assert it_db.run_command("MATCH (:Person)-[r:HAS_ROLE]->(:Entity) RETURN count(r) AS n")[0]["n"] == 5


def test_an_officer_who_is_an_sec_filer_too_stands_under_the_cik(it_db):
    """An officer's number is one of several a person can have, a CIK the only
    one: whichever entry a merge keeps, the person stands under the CIK, and
    the next run finds them there (Nelson Peltz, findings item 446)."""
    from app.person_merge import merge_person_records
    _seed(it_db)
    peltz = [_item("nelson", "PELTZ, Nelson")]
    _run(peltz)
    it_db.run_command("CREATE (:Person {id: 'sec:0000928265', full_name: 'Nelson Peltz', sec_cik: '0000928265', source_id: 'sec-edgar'})")
    it_db.run_command("MATCH (p:Person {id: 'sec:0000928265'}), (e:Entity {id: 'lei:us'}) "
                      "CREATE (p)-[:HAS_ROLE {role: 'Director', source_id: 'sec-edgar'}]->(e)")
    assert merge_person_records("choff:nelson", "sec:0000928265", reason="a filing names the person with both") == "sec:0000928265"
    for _ in range(2):
        assert [r["id"] for r in it_db.run_command("MATCH (p:Person) RETURN p.id AS id")] == ["sec:0000928265"]
        assert list(_seats(it_db)) == [("sec:0000928265", "Director")]
        assert [(r["o"], r["n"]) for r in it_db.run_command(
            "MATCH (m:MergedId) RETURN m.old_id AS o, m.new_id AS n")] == [("choff:nelson", "sec:0000928265")]
        assert {r["f"] for r in it_db.run_command("MATCH (c:Claim) RETURN c.from_id AS f")} == {"sec:0000928265"}
        _run(peltz)
    _run([_item("nelson", "PELTZ, Nelson", resigned_on="2026-09-30")])
    assert str(_seats(it_db)[("sec:0000928265", "Director")]["until"])[:10] == "2026-09-30"


def test_only_and_limit_narrow_the_run(it_db):
    _seed(it_db)
    it_db.run_command("CREATE (:Entity {id: 'gb-coh:00000002', name: 'Second Ltd', type: 'company', "
                      "name_normalized: 'second', companies_house_id: '00000002'})")
    assert _run([], only=["08415302"])[1] == ["08415302"]
    assert _run([], limit=1)[1] == ["00000002"]


def test_a_source_switched_off_in_the_scraper_panel_reads_nothing(it_db):
    """The gate unmocked: the catalogue's own Source node, switched off."""
    _seed(it_db)
    assert _run(ITEMS)[0]["status"] == "ok"                       # a new source starts switched on
    it_db.run_command("MATCH (s:Source {id: 'ch-officers'}) SET s.enabled = false")
    out, asked = _run(ITEMS)
    assert out == {"status": "disabled"} and asked == []


def test_a_nationality_fills_an_empty_field_and_never_replaces_one(it_db):
    _seed(it_db)
    it_db.run_command("CREATE (:Person {id: 'choff:jane', full_name: 'Jane Mary Smith', nationalities: ['FR']})")
    it_db.run_command("CREATE (:Person {id: 'choff:omar', full_name: 'Omar Khan'})")
    _run([ITEMS[0], _item("omar", "KHAN, Omar", role="llp-member", nationality="Irish")])
    nats = {r["id"]: r["nat"] for r in it_db.run_command("MATCH (p:Person) RETURN p.id AS id, p.nationalities AS nat")}
    assert nats == {"choff:jane": ["FR"], "choff:omar": ["IE"]}


# ── a name with a title part (findings item 120) ────────────────────────────

def _titled():
    # a fresh one each time: the run puts the split on the item it read
    return _item("julie", "MERRICK, Julie, Dr")


def _run_named(items, split):
    with patch.object(ch, "fetch_name_elements", return_value=split) as asked:
        out, _ = _run(items)
    return out, [c.args[1] for c in asked.call_args_list]


def _name(it_db, pid):
    return it_db.run_command(f"MATCH (p:Person {{id: '{pid}'}}) RETURN p.first_name AS f, p.last_name AS l, "
                             "p.full_name AS n, p.search_text AS s")[0]


def test_a_title_after_the_forenames_is_not_part_of_the_name(it_db):
    """The register writes "MERRICK, Julie, Dr"; 56 people on dev were written
    "Julie, Dr Merrick". The split of the name is asked for that officer only."""
    _seed(it_db)
    out, asked = _run_named([_titled(), ITEMS[0]], {"title": "Dr", "forename": "Julie", "surname": "MERRICK"})
    assert asked == ["julie"] and out["names_asked"] == 1
    p = _name(it_db, "choff:julie")
    assert (p["f"], p["l"], p["n"]) == ("Julie", "Merrick", "Julie Merrick")


def test_without_the_split_the_title_part_is_left_out(it_db):
    _seed(it_db)
    _run_named([_titled()], None)                          # both requests failed
    assert _name(it_db, "choff:julie")["n"] == "Julie Merrick"


def test_a_second_run_corrects_a_name_the_first_wrote_wrong(it_db):
    """Dev holds the 56 under their wrong names: the register is the only
    source of a `choff:` person's name, so a re-run rewrites it."""
    _seed(it_db)
    _run_named([_titled()], {"title": "Dr", "forename": "Julie", "surname": "MERRICK"})
    it_db.run_command("MATCH (p:Person {id: 'choff:julie'}) SET p.first_name = 'Julie, Dr', "
                      "p.full_name = 'Julie, Dr Merrick', p.search_text = 'julie, dr merrick', p.aliases = ['Jools Example']")
    _run_named([_titled()], {"title": "Dr", "forename": "Julie", "surname": "MERRICK"})
    p = _name(it_db, "choff:julie")
    # found by the name a merge gave them, too (findings item 428)
    assert (p["f"], p["n"], p["s"]) == ("Julie", "Julie Merrick", "Julie Merrick Jools Example")
    assert it_db.run_command("MATCH (p:Person) WHERE p.id STARTS WITH 'choff:' RETURN count(p) AS n")[0]["n"] == 1


def test_a_name_another_source_or_a_merge_chose_is_left_alone(it_db):
    from app.merged_ids import record_merge_sql
    _seed(it_db)
    _run_named([_titled(), ITEMS[0]], None)
    # Jane's node was merged into a Wikidata person, who is called otherwise there
    it_db.run_command("CREATE (:Person {id: 'wd:Q1', full_name: 'Jane M. Smith-Jones', source_id: 'wikidata'})")
    it_db.run_command("MATCH (p:Person {id: 'choff:jane'}) DETACH DELETE p")
    record_merge_sql("choff:jane", "wd:Q1", "Person")
    # Julie's own node was taken over by another source's name
    it_db.run_command("MATCH (p:Person {id: 'choff:julie'}) SET p.source_id = 'wikidata', p.full_name = 'Dr Julie Merrick'")
    _run_named([_titled(), ITEMS[0]], None)
    assert _name(it_db, "wd:Q1")["n"] == "Jane M. Smith-Jones"
    assert _name(it_db, "choff:julie")["n"] == "Dr Julie Merrick"


# ── the history, and a term told from the one before it (findings item 121) ──

def _all_seats(it_db):
    return sorted((r["pid"], r["role"], str(r["since"])[:10], str(r["until"])[:10] if r["until"] else None)
                  for r in it_db.run_command(
        f"MATCH (p:Person)-[r:HAS_ROLE]->(e:Entity {{id: '{CO}'}}) RETURN p.id AS pid, r.role AS role, "
        "r.since AS since, r.until AS until"))


WELDON = [_item("weldon", "WELDON, Thomas Daryl", appointed="2010-01-01"),
          _item("weldon", "WELDON, Thomas Daryl", appointed="1997-02-10", resigned_on="2005-07-29")]


def test_with_the_history_a_resigned_person_is_a_person_and_a_closed_seat(it_db):
    _seed(it_db)
    out, _ = _run(ITEMS, history=True)
    assert (out["written"], out["past"], out["ended"], out["resigned"], out["corporate"]) == (2, 1, 0, 1, 1)
    assert ("choff:gone", "Director", "2014-10-16", "2018-06-30") in _all_seats(it_db)
    people = {r["id"]: r["full"] for r in it_db.run_command("MATCH (p:Person) RETURN p.id AS id, p.full_name AS full")}
    assert people == {"choff:jane": "Jane Mary Smith", "choff:omar": "Omar Khan", "choff:gone": "Peter Old"}
    note = it_db.run_command("MATCH (r:ScrapeRun) RETURN r.error AS note")[0]["note"]     # the run's note
    assert "1 past seats (history)" in note
    # a second run writes nothing twice
    out, _ = _run(ITEMS, history=True)
    assert len(_all_seats(it_db)) == 3 and it_db.run_command("MATCH (p:Person) RETURN count(p) AS n")[0]["n"] == 3


def test_without_the_history_a_rerun_does_not_write_the_earlier_term(it_db):
    """Item 121: the first run wrote the serving term, and the SECOND wrote
    the term before it as a closed seat — matched to the open seat by person
    and role, whatever its dates."""
    _seed(it_db)
    for _ in range(2):
        out, _ = _run(WELDON)
        assert (out["written"], out["ended"], out["past"]) == (1, 0, 0)
        assert _all_seats(it_db) == [("choff:weldon", "Director", "2010-01-01", None)]


def test_with_the_history_both_terms_are_seats_and_the_serving_one_stays_open(it_db):
    _seed(it_db)
    for _ in range(2):
        out, _ = _run(WELDON, history=True)
        assert (out["written"], out["past"], out["ended"]) == (1, 1, 0)
        assert _all_seats(it_db) == [("choff:weldon", "Director", "1997-02-10", "2005-07-29"),
                                     ("choff:weldon", "Director", "2010-01-01", None)]


@pytest.mark.parametrize("history", [False, True])
def test_resigned_and_appointed_again_the_same_day_is_one_seat_that_stays_open(it_db, history):
    """No day between the two records: one tenure. The resigned record must not
    end the seat its holder serves in — and with the history it gives the seat
    its earlier start."""
    _seed(it_db)
    items = [_item("weldon", "WELDON, Thomas Daryl", appointed="2010-01-01"),
             _item("weldon", "WELDON, Thomas Daryl", appointed="1997-02-10", resigned_on="2010-01-01")]
    for _ in range(2):
        out, _ = _run(items, history=history)
        assert (out["written"], out["ended"], out["past"]) == (1, 0, 0)
        assert _all_seats(it_db) == [("choff:weldon", "Director", "1997-02-10" if history else "2010-01-01", None)]


@pytest.mark.parametrize("history", [False, True])
def test_a_resignation_from_the_open_seat_ends_it_with_or_without_the_history(it_db, history):
    _seed(it_db)
    _run(ITEMS, history=history)
    later = [_item("jane", "SMITH, Jane Mary", resigned_on="2026-09-30"), *ITEMS[1:]]
    out, _ = _run(later, history=history)
    assert out["ended"] == 1
    assert ("choff:jane", "Director", "2014-10-16", "2026-09-30") in _all_seats(it_db)
    assert len([s for s in _all_seats(it_db) if s[0] == "choff:jane"]) == 1


def test_the_history_follows_a_merged_person(it_db):
    """A resigned officer whose node a merge moved is written on the survivor."""
    _seed(it_db)
    _run(ITEMS, history=True)
    it_db.run_command("CREATE (:Person {id: 'wd:Q1', full_name: 'Peter Old', aliases: []})")
    from app.merged_ids import record_merge_sql
    it_db.run_command("MATCH (p:Person {id: 'choff:gone'}) DETACH DELETE p")
    record_merge_sql("choff:gone", "wd:Q1", "Person")
    _run(ITEMS, history=True)
    assert ("wd:Q1", "Director", "2014-10-16", "2018-06-30") in _all_seats(it_db)
    assert it_db.run_command("MATCH (p:Person {id: 'choff:gone'}) RETURN count(p) AS n")[0]["n"] == 0


def test_a_resignation_ends_the_seat_of_its_own_term_and_not_with_an_earlier_one(it_db):
    """The person has left for good: the register lists the term that just
    ended and the one before it. Only the open seat's own term ends it; the
    earlier one is not written without the history."""
    _seed(it_db)
    _run(WELDON)
    left = [_item("weldon", "WELDON, Thomas Daryl", appointed="2010-01-01", resigned_on="2026-03-31"), WELDON[1]]
    out, _ = _run(left)
    assert (out["written"], out["ended"], out["past"]) == (0, 1, 0)
    assert _all_seats(it_db) == [("choff:weldon", "Director", "2010-01-01", "2026-03-31")]
    out, _ = _run(left, history=True)
    assert _all_seats(it_db) == [("choff:weldon", "Director", "1997-02-10", "2005-07-29"),
                                 ("choff:weldon", "Director", "2010-01-01", "2026-03-31")]
