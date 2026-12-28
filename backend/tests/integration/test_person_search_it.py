"""
People have to be findable, and must not be written as companies.

Both of these were live on the dev graph at once, from one search for "Larry Page":

* **He could not be found.** `/search` matches persons through a FULL_TEXT index on
  `search_text`, and nothing on the write path ever set it — 174 of 177 persons had
  none, so person search returned nothing for almost everybody in the graph.
* **He was written as a company.** `infer_entity_type` falls back to "company" for any
  P31 it does not recognise, and Q5 (human) is one of those. Owners and officers are
  checked for Q5 before they are written; the *search target* never was.

Against a real ArcadeDB because both live in Cypher a mocked session would accept
regardless — the first is a column that silently stayed null, the second a query
that wrote the wrong node type perfectly successfully.
"""
import pytest
from app.scraper import graph_writer

pytestmark = pytest.mark.integration


@pytest.fixture
def runner(it_db, monkeypatch):
    from app.config import settings
    from app.scraper import runner as mod, sources

    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_WIKIDATA_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_AUTODEDUP_ENABLED", False)
    monkeypatch.setattr(sources, "get_source_enabled", lambda _n: True)
    return mod


def _person(full_name):
    from app.db.arcadedb import run_sql
    rows = run_sql("SELECT full_name, search_text, aliases FROM Person WHERE full_name = :n",
                   {"n": full_name})
    return rows[0] if rows else None


def _find(query):
    """What /search would return, ranked, through the same code path."""
    from app.routers.search import search
    return [(r["type"], r["node"].get("name") or r["node"].get("full_name"))
            for r in search(q=query, limit=10)]


class TestAPersonIsFindable:
    def test_a_person_written_by_name_gets_search_text(self, runner):
        graph_writer._upsert_person_by_name("Ada Lovelace", source_id=None)
        assert _person("Ada Lovelace")["search_text"] == "Ada Lovelace"

    def test_a_person_written_with_detail_gets_search_text(self, runner):
        runner._upsert_person(full_name="Larry Page", nationality="US", description="",
                              wikidata_id="Q4934", aliases=["Lawrence Edward Page"])
        assert _person("Larry Page")["search_text"] == "Larry Page Lawrence Edward Page"

    def test_and_search_actually_finds_them(self, runner):
        # The end of the story: the column exists so this query works.
        runner._upsert_person(full_name="Larry Page", nationality="US", description="",
                              wikidata_id="Q4934", aliases=["Lawrence Edward Page"])
        assert ("Person", "Larry Page") in _find("Larry Page")

    def test_an_alias_finds_them_too(self, runner):
        runner._upsert_person(full_name="Larry Page", nationality="US", description="",
                              wikidata_id="Q4934", aliases=["Lawrence Edward Page"])
        assert ("Person", "Larry Page") in _find("Lawrence")

    def test_aliases_arriving_later_are_folded_in(self, runner):
        # First written without them, enriched by the next scrape: the derived
        # column has to be recomputed, not blank-filled, or the alias is never
        # searchable.
        runner._upsert_person(full_name="Larry Page", nationality="US", description="", wikidata_id="Q4934")
        assert _person("Larry Page")["search_text"] == "Larry Page"

        runner._upsert_person(full_name="Larry Page", nationality="US", description="",
                              wikidata_id="Q4934", aliases=["Lawrence Edward Page"])
        assert "Lawrence" in _person("Larry Page")["search_text"]
        assert ("Person", "Larry Page") in _find("Lawrence")

    def test_a_second_reading_keeps_the_names_others_gave(self, runner, it_db):
        """Findings item 428: Elon Musk's item, read again with another company, wrote
        the text from its own names, and the SEC's spelling left the search."""
        def read(name):
            runner._upsert_person(full_name=name, nationality="US", description="", wikidata_id="Q4934",
                                  aliases=["Lawrence Edward Page"])
        read("Larry Page")
        it_db.run_command("MATCH (p:Person) SET p.aliases = ['Page Lawrence', 'Larrie Page']")
        read("Larry Page")
        assert _person("Larry Page")["aliases"] == ["Page Lawrence", "Larrie Page", "Lawrence Edward Page"]
        assert ("Person", "Larry Page") in _find("Larrie") and ("Person", "Larry Page") in _find("Edward")
        read("L. E. Page")                      # the item has another label now: the name stays, the label finds them
        assert _person("Larry Page")["aliases"][-1] == "L. E. Page"
        assert _person("Larry Page")["search_text"].startswith("Larry Page Page Lawrence")

    def test_a_name_a_merge_brings_finds_the_one_who_stays(self, it_db):
        """'Noriega' found nobody: the name stood among Alfonso de Angoitia's aliases only (item 428)."""
        from app.person_merge import merge_person_records
        for pid, name in (("a", "Alfonso de Angoitia"), ("b", "Alfonso de Angoitia Noriega")):
            it_db.run_command("CREATE (:Person {id: $id, full_name: $n, search_text: $n})", {"id": pid, "n": name})
        assert ("Person", "Alfonso de Angoitia") not in _find("Noriega")
        merge_person_records("a", "b")
        assert _find("Noriega") == [("Person", "Alfonso de Angoitia")]

    def test_somebody_written_by_hand_is_found_too(self, it_db):
        from app.models.person import PersonCreate
        from app.routers.persons import create_person, update_person
        who = {"role": "contributor"}
        made = create_person(PersonCreate(first_name="Mathias", last_name="Döpfner", aliases=["M. Example"]), _=who)
        assert _find("dopfner") == [("Person", "Mathias Döpfner")] == _find("Example")
        update_person(made["id"], PersonCreate(first_name="Mathias", last_name="Sample"), _=who)
        assert _find("Sample") == [("Person", "Mathias Sample")] and _find("dopfner") == []


class TestAPersonLeadsForTheirOwnName:
    """findings item 230: the ranking read `name`, which a Person does not
    have — somebody without aliases lost their own name to every namesake of
    one word whose aliases held it."""

    @pytest.fixture
    def people(self, runner):
        # the namesakes first, so the index has them ahead
        runner._upsert_person(full_name="John Doerr", nationality="US", description="",
                              wikidata_id="Q1380459", aliases=["L. John Doerr", "Louis John Doerr"])
        runner._upsert_person(full_name="Paul Walker", nationality="US", description="",
                              wikidata_id="Q213864", aliases=["Paul William Walker"])
        graph_writer._upsert_person_by_name("John Kent Walker", source_id=None)

    @pytest.mark.parametrize("query", ["John Kent Walker", "Walker John Kent", "Kent Walker", "john walker"])
    def test_first_for_the_name_and_its_parts(self, people, query):
        assert _find(query)[0] == ("Person", "John Kent Walker")

    def test_the_namesake_leads_for_their_own(self, people):
        assert _find("John Doerr")[0] == ("Person", "John Doerr")
        assert _find("Paul Walker")[0] == ("Person", "Paul Walker")

    def test_the_resolver_names_the_same_person(self, people):
        from app.name_search import resolve_best_person
        assert resolve_best_person("John Kent Walker")["full_name"] == "John Kent Walker"
        assert resolve_best_person("john walker")["full_name"] == "John Kent Walker"


class TestAHumanIsNotACompany:
    def _wikidata_says(self, runner, monkeypatch, instances, name="Larry Page"):
        monkeypatch.setattr(runner, "fetch_company_data",
                            lambda qid: {"name": name, "instances": instances,
                                         "description": "", "aliases": []})

    def test_a_human_search_target_writes_no_entity(self, runner, monkeypatch):
        from app.db.arcadedb import run_sql

        self._wikidata_says(runner, monkeypatch, ["Q5"])
        runner._scrape_node("Q4934", 0, set(), [], source_id="s1")

        assert run_sql("SELECT count(*) AS n FROM Entity")[0]["n"] == 0, \
            "a person was written into the company graph"

    def test_a_company_search_target_still_writes_one(self, runner, monkeypatch):
        from app.db.arcadedb import run_sql

        # Q4830453 = business. The guard must be about humans, not about every
        # P31 the type table does not list.
        self._wikidata_says(runner, monkeypatch, ["Q4830453"], name="Acme GmbH")
        runner._scrape_node("Q42", 0, set(), [], source_id="s1")

        assert run_sql("SELECT count(*) AS n FROM Entity")[0]["n"] == 1

    def test_an_unknown_type_is_still_treated_as_a_company(self, runner, monkeypatch):
        # The existing fallback is deliberate — Wikidata has endless company
        # classes — and this change must not narrow it.
        from app.db.arcadedb import run_sql

        self._wikidata_says(runner, monkeypatch, ["Q99999999"], name="Odd Co")
        runner._scrape_node("Q43", 0, set(), [], source_id="s1")

        assert run_sql("SELECT count(*) AS n FROM Entity")[0]["n"] == 1


class TestTheProfileCarriesAHistory:
    """A career is ended roles. The profile used to drop them, so Steve Jobs came
    back with three positions out of six — missing both spells on Apple's board
    and his run as its CEO — and no timeline could show what was never sent."""

    def _jobs(self, runner):
        person = graph_writer._upsert_person_by_name("Steve Jobs", source_id=None)
        apple = graph_writer._upsert_entity_by_name(name="Apple Inc.", entity_type="company")
        runner._upsert_role(person, apple, "Board Member", "s1",
                            since="1977-03-01", until="1985-09-01")
        runner._upsert_role(person, apple, "Board Member", "s1",
                            since="1997-01-01", until="2011-10-05")
        runner._upsert_role(person, apple, "Founder", "s1", since="1976-04-01")
        return person

    def _positions(self, person_id):
        from app.routers.search import get_person_profile
        return [(p["entity"]["name"], p["role"].get("role"), p["role"].get("since"))
                for p in get_person_profile(person_id)["positions"]]

    def test_an_ended_role_is_returned(self, runner):
        person = self._jobs(runner)
        assert ("Apple Inc.", "Board Member", "1977-03-01") in self._positions(person)

    def test_both_spells_survive(self, runner):
        # Keyed on the start date, not just company + role — the same identity
        # the writer uses. Collapsing them loses the second appointment, which is
        # usually the one worth knowing about.
        person = self._jobs(runner)
        boards = [p for p in self._positions(person) if p[1] == "Board Member"]
        assert len(boards) == 2 and {b[2] for b in boards} == {"1977-03-01", "1997-01-01"}

    def test_a_current_role_still_comes_back(self, runner):
        person = self._jobs(runner)
        assert ("Apple Inc.", "Founder", "1976-04-01") in self._positions(person)

    def test_an_accidental_duplicate_is_still_collapsed(self, runner):
        # Deduping still has a job: the same assertion twice is one position.
        person = self._jobs(runner)
        apple = graph_writer._upsert_entity_by_name(name="Apple Inc.", entity_type="company")
        runner._upsert_role(person, apple, "Board Member", "s2", since="1977-03-01")
        boards = [p for p in self._positions(person) if p[1] == "Board Member"]
        assert len(boards) == 2
