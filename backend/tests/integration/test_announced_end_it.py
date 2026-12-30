"""An end that lies ahead is an announcement, against a real ArcadeDB (findings
item 415). HubSpot reported in December 2026 that its CFO leaves on 2027-02-11,
and its page left the CFO out at once, two months early. What is in force today
has no end, or one that lies ahead (`app.db.edge_filters.not_ended`): every read
says so, a filing may still move the day, and what ends the seat sooner still
does.

Three of everything here: one without an end, one that ends in 2999, one that
ended in 2018."""
import pytest

from app.scraper.graph_writer import _upsert_role
from app.scraper.sec_writer import _close_role_sec, _upsert_role_sec

pytestmark = pytest.mark.integration

AHEAD, OVER = "2999-02-11", "2018-03-31"
STATES = {"open": None, "ahead": AHEAD, "over": OVER}
SEC, WD = "sec-edgar", "wikidata"


def _node(db, nid, label="Entity", **props):
    props = {"id": nid, "name" if label != "Person" else "full_name": nid, **props}
    db.run_command(f"CREATE (:{label} {{{', '.join(f'{k}: ${k}' for k in props)}}})", props)


def _edge(db, a, b, edge="OWNS", kinds=("Entity", "Entity"), **props):
    db.run_command(f"MATCH (a:{kinds[0]} {{id: $a_}}), (b:{kinds[1]} {{id: $b_}}) "
                   f"CREATE (a)-[:{edge} {{{', '.join(f'{k}: ${k}' for k in props)}}}]->(b)", {"a_": a, "b_": b, **props})


def _seat(db, person, company, **props):
    _edge(db, person, company, "HAS_ROLE", ("Person", "Entity"), **{"role": "CFO", "source_id": SEC, **props})


@pytest.fixture
def graph(it_db):
    """`hub`, with an owner, a subsidiary and a CFO in each of the three states."""
    _node(it_db, "hub", type="company")
    for state, until in STATES.items():
        _node(it_db, f"own-{state}", type="company")
        _node(it_db, f"sub-{state}", type="company")
        _node(it_db, f"p-{state}", "Person")
        _edge(it_db, f"own-{state}", "hub", until=until, source_id="gleif", direct_or_indirect="direct")
        _edge(it_db, "hub", f"sub-{state}", until=until, source_id="gleif", direct_or_indirect="direct")
        _seat(it_db, f"p-{state}", "hub", until=until)
    return it_db


def _ends(db, a, b, edge="OWNS"):
    return [r["until"] for r in db.run_sql(
        f"SELECT until FROM {edge} WHERE @out.id = :a AND @in.id = :b ORDER BY until", {"a": a, "b": b})]


class TestWhatAReaderSees:
    def test_on_the_companys_page(self, graph):
        from app.routers.search import get_full_profile
        page = get_full_profile("hub")
        assert {x["person"]["id"]: x["role"].get("until") for x in page["executives"]} == {"p-open": None, "p-ahead": AHEAD}
        assert {x["entity"]["id"] for x in page["subsidiaries"]} == {"sub-open", "sub-ahead"}
        assert {x["owner"]["id"] for x in page["owners"]} == {"own-open", "own-ahead"}
        assert [page["counts"][s] for s in ("executives", "subsidiaries", "owners")] == [2, 2, 2]

    def test_the_present_is_the_journey_to_today(self, graph):
        """Until item 415 the two disagreed: the page left out who a journey to the same day still showed."""
        from app.db.edge_filters import today
        from app.routers.search import get_full_profile

        def shown(page):
            return ({x["person"]["id"] for x in page["executives"]}, {x["entity"]["id"] for x in page["subsidiaries"]},
                    {x["owner"]["id"] for x in page["owners"]}, page["counts"])
        assert shown(get_full_profile("hub")) == shown(get_full_profile("hub", as_of=today()))

    def test_in_the_list_of_owners_and_in_the_tree(self, graph):
        from app.routers.relationships import owners_of
        from app.subsidiary_tree import subsidiary_tree_of
        assert {o["owner"]["id"] for o in owners_of("hub")[0]} == {"own-open", "own-ahead"}
        _node(graph, "below", type="company")
        _edge(graph, "sub-ahead", "below", source_id="gleif")
        tree = subsidiary_tree_of("hub")
        assert {n["entity"]["id"] for n in tree["nodes"]} == {"sub-open", "sub-ahead", "below"}
        cut = subsidiary_tree_of("hub", max_nodes=1)
        assert cut["truncated"] and cut["total"] == 3          # counted by the walk without a cap

    def test_on_the_timeline(self, graph):
        from app.timeline import ownership_history_of
        events, _ = ownership_history_of("hub")
        assert {(e["kind"], e["party"]["id"].split("-")[1]): e["active"] for e in events} == {
            (kind, state): state != "over" for kind in ("ownership_in", "ownership_out", "role") for state in STATES}

    def test_in_a_filing_group(self, graph):
        """Who announced to leave the group is a party of it still, and what it holds until then is held."""
        from app.ownership_summary import _group_holdings, _group_parties, _voting_groups_of
        from app.suppressions import Guard
        from app.database import db
        _node(graph, "g", "VotingGroup")
        for state, until in STATES.items():
            _edge(graph, f"p-{state}", "g", "MEMBER_OF", ("Person", "VotingGroup"), until=until)
            _edge(graph, "g", f"sub-{state}", kinds=("VotingGroup", "Entity"), until=until)
        with db.get_session() as session:
            members, former = _group_parties(session, "g", set(), None)
            held = _group_holdings(session, "g", Guard(set(), set()))
            groups = {state: len(_voting_groups_of(session, f"p-{state}", Guard(set(), set()), "Person")) for state in STATES}
        assert ([m["party"]["id"] for m in members], [m["party"]["id"] for m in former]) == (["p-ahead", "p-open"], ["p-over"])
        assert len(held) == 2 and groups == {"open": 1, "ahead": 1, "over": 0}

    def test_in_what_controls_what(self, graph):
        from app.database import db
        from app.name_search import _owned_among
        from app.ownership_summary import _controls_among
        from app.person_evidence import CompanySide
        ids = ["hub", *(f"own-{s}" for s in STATES)]
        assert _controls_among(ids) == {"hub": {"own-open", "own-ahead"}}
        assert _owned_among(ids) == {"hub": {"own-open", "own-ahead"}}
        with db.get_session() as session:
            assert CompanySide(session).parents("hub") == {"own-open", "own-ahead"}

    def test_in_the_quality_report(self, graph):
        from app.quality import quality_report
        graph.run_command("CREATE (:Source {id: 'gleif', name: 'GLEIF'})")
        by = quality_report()["owns_by_source"]["GLEIF"]
        assert (by["edges"], by["closed"]) == (6, 2)

    def test_one_seat_two_sources_name_settles_a_jr(self, it_db):
        """The seat both name is one that is held, until February too (`same_person.same_seat`)."""
        from app import same_person
        from app.database import db
        _node(it_db, "hub", type="company")
        for pid, source in (("sec:1", SEC), ("wd:Q1", WD)):
            _node(it_db, pid, "Person")
            _seat(it_db, pid, "hub", source_id=source, since="2018-06-18", until=AHEAD)

        def settled():
            with db.get_session() as session:
                return same_person.same_seat(session, [{"id": "sec:1", "full_name": "Kate Bueker"},
                                                       {"id": "wd:Q1", "full_name": "Kate Bueker Jr."}], lambda n: ("kate", "bueker"))
        assert settled() == "the SEC and Wikidata both name the same seat: CFO of hub"
        _node(it_db, "wd:Q2", "Person", aliases=["Kate Bueker"])        # a second bearer of the name leaves in 2999 too
        _seat(it_db, "wd:Q2", "hub", source_id=WD, since="1990-01-01", until=AHEAD)
        assert settled() is None
        it_db.run_command("MATCH (:Person {id: 'wd:Q2'})-[r:HAS_ROLE]->(:Entity {id: 'hub'}) SET r.until = $u", {"u": OVER})
        assert settled() is not None


class TestWhatAContributorCloses:
    def test_a_holding_and_a_seat_with_an_announced_end_take_the_real_one(self, graph):
        from fastapi import HTTPException

        from app.routers.relationships import close_owns_relationship, close_role_relationship
        for state in ("open", "ahead"):
            close_owns_relationship(f"own-{state}", "hub", "2026-06-30", _={})
            close_role_relationship(f"p-{state}", "hub", "2026-06-30", _={})
            assert _ends(graph, f"own-{state}", "hub") == _ends(graph, f"p-{state}", "hub", "HAS_ROLE") == ["2026-06-30"]
        for close, who in ((close_owns_relationship, "own-over"), (close_role_relationship, "p-over")):
            with pytest.raises(HTTPException) as refused:
                close(who, "hub", "2026-06-30", _={})
            assert refused.value.status_code == 404
        assert _ends(graph, "own-over", "hub") == _ends(graph, "p-over", "hub", "HAS_ROLE") == [OVER]

    @pytest.mark.parametrize("kind, holder, edge, role", [("owns", "own", "OWNS", ""), ("role", "p", "HAS_ROLE", "CFO")])
    def test_a_suppressed_line_goes_while_it_is_in_force(self, graph, kind, holder, edge, role):
        from app.routers import flags
        for state in STATES:
            graph.run_command(
                "CREATE (:Flag {id: $id, target_kind: $kind, from_id: $f, to_id: 'hub', role: $role, category: 'wrong', "
                "status: 'open', reporter_kind: 'anon', reporter_id: '', reporter_fp: 'x', note: '', node_id: '', "
                "created_at: '2026', updated_at: '2026'})", {"id": f"flg-{state}", "kind": kind, "f": f"{holder}-{state}", "role": role})
            flags.suppress_flag(f"flg-{state}", _=None)
        assert {s: _ends(graph, f"{holder}-{s}", "hub", edge) for s in STATES} == {"open": [], "ahead": [], "over": [OVER]}


class TestTheSeatAFilingAnnouncesToEnd:
    """Kathryn Bueker, HubSpot: the 8-K of December names the day in February."""
    DEC, FEB = "https://www.sec.gov/dec-8k", "https://www.sec.gov/feb-8k"

    @pytest.fixture
    def cfo(self, it_db):
        _node(it_db, "hub", type="company")
        _node(it_db, "kb", "Person")
        _upsert_role_sec("kb", "hub", "CFO", SEC, since="2018-06-18", source_url="u-form4", source_date="2026-11-20",
                         filing_type="Form 4", read_from="field")
        assert self._leaves(AHEAD, self.DEC, "2026-12-10") == 1
        return it_db

    def _leaves(self, day, url, filed, newer=None, role="CFO"):
        return _close_role_sec("kb", "hub", day, role=role, source_id=SEC, source_url=url, source_date=filed,
                               read_from="narrative", filing_type="8-K", newer=newer or (url,))

    @staticmethod
    def _seat(db):
        [seat] = db.run_sql("SELECT role, since, until, until_source_url, source_url, form4_asked_at FROM HAS_ROLE")
        [claim] = db.run_sql("SELECT until, until_source_url FROM Claim WHERE kind = 'role'")
        assert (claim["until"], claim["until_source_url"]) == (seat["until"], seat["until_source_url"])
        return seat

    def test_the_next_form_4_finds_it_held_and_leaves_the_day(self, cfo):
        """An insider files Form 4s until the day of leaving: one seat, not a second beside the "ended" one."""
        _upsert_role_sec("kb", "hub", "Chief Financial Officer", SEC, source_url="u-later", source_date="2026-12-20",
                         filing_type="Form 4", read_from="field")
        seat = self._seat(cfo)
        assert (seat["until"], seat["until_source_url"], seat["source_url"]) == (AHEAD, self.DEC, "u-later")

    @pytest.mark.parametrize("day", ["2999-06-30", "2998-12-31", "2026-12-24"])
    def test_a_newer_filing_moves_the_day(self, cfo, day):
        assert self._leaves(day, self.FEB, "2027-01-20") == 1
        seat = self._seat(cfo)
        assert (seat["until"], seat["until_source_url"]) == (day, self.FEB)

    def test_an_older_one_does_not_nor_the_same_read_again(self, cfo):
        """The 8-Ks are read newest first, in every run: the newest word stands."""
        assert self._leaves("2999-01-01", "https://www.sec.gov/nov-8k", "2026-11-30",
                            newer=(self.DEC, "https://www.sec.gov/nov-8k")) == 0
        assert self._leaves(AHEAD, self.DEC, "2026-12-10") == 0
        assert self._leaves(AHEAD, self.FEB, "2027-01-20") == 0          # nor a newer one that repeats the day
        assert self._seat(cfo)["until"] == AHEAD and self._seat(cfo)["until_source_url"] == self.DEC

    def test_a_day_that_has_passed_is_not_moved(self, cfo):
        self._leaves("2026-12-24", self.FEB, "2026-12-23")
        assert self._leaves("2999-06-30", "https://www.sec.gov/x", "2027-01-20") == 0
        assert self._seat(cfo)["until"] == "2026-12-24"

    def test_the_own_form_4s_are_still_looked_for(self, cfo):
        from app.scraper import runner_sec
        assert [s["id"] for s in runner_sec._seats_to_ask("hub")] == ["kb"]
        assert runner_sec.seat_holders_without_holdings("hub") == frozenset({"kb"})
        runner_sec._mark_seat_asked("kb", "hub")
        assert self._seat(cfo)["form4_asked_at"]
        cfo.run_command("MATCH (:Person {id: 'kb'})-[r:HAS_ROLE]->(:Entity {id: 'hub'}) SET r.until = $u", {"u": OVER})
        assert runner_sec._seats_to_ask("hub") == [] and runner_sec.seat_holders_without_holdings("hub") == frozenset()

    def test_the_scrape_reads_the_8ks_for_who_is_leaving(self, cfo, monkeypatch):
        """The pass over the seat holders asks for the departure until the seat is over, and hands on what was filed since."""
        from app.scraper import runner_sec, sec_insiders
        monkeypatch.setattr(sec_insiders, "fetch_insider_holding", lambda *a, **k: None)
        dec = {"name": "kb", "role": "CFO", "until": "2999-01-01", "source_url": self.DEC, "source_date": "2026-12-10"}
        feb = {**dec, "until": "2999-06-30", "source_url": self.FEB, "source_date": "2027-01-20", "newer": (self.FEB,)}
        for found, day in (({**dec, "source_url": "https://www.sec.gov/nov-8k", "newer": (self.DEC,)}, AHEAD), (feb, "2999-06-30")):
            asked = []
            monkeypatch.setattr(sec_insiders, "fetch_departures", lambda cik, names, d=found: asked.extend(names) or [d])
            scraped = []
            runner_sec._seat_holders_pass("hub", "1404655", "HubSpot", None, SEC, scraped)
            assert asked == ["kb"] and self._seat(cfo)["until"] == day
            assert [s["role"] for s in scraped] == ([] if day == AHEAD else ["departed CFO"])

    def test_death_ends_it_sooner(self, cfo):
        from app.roles import end_seats_at_death
        cfo.run_command("MATCH (p:Person {id: 'kb'}) SET p.death_date = '2026-12-25'")
        end_seats_at_death("kb")
        [seat] = cfo.run_sql("SELECT until, until_reason FROM HAS_ROLE")
        assert (seat["until"], seat["until_reason"]) == ("2026-12-25", "death")

    def test_so_does_the_end_of_the_company(self, cfo):
        from app.dissolution import end_at_dissolution, heal_ends_at_dissolution
        cfo.run_command("MATCH (e:Entity {id: 'hub'}) SET e.dissolved_on = '2026-12-24'")
        assert heal_ends_at_dissolution(apply=False)["closed"] == 1
        assert end_at_dissolution("hub")["closed"] == 1
        [seat] = cfo.run_sql("SELECT until, until_reason FROM HAS_ROLE")
        assert (seat["until"], seat["until_reason"]) == ("2026-12-24", "dissolution")


class TestTheTermWikidataStates:
    """An item can say that a term runs until next October, and change its mind."""
    ITEM, OTHER = "https://www.wikidata.org/wiki/Q1", "https://www.sec.gov/dec-8k"

    @pytest.fixture
    def chair(self, it_db):
        _node(it_db, "hub", type="company")
        _node(it_db, "kb", "Person")
        self._states(AHEAD)
        return it_db

    def _states(self, until, url=ITEM, since="2020-01-01"):
        _upsert_role("kb", "hub", "Chairman", WD, since=since, until=until, source_url=url)

    def _ends(self, db):
        return [(r["until"], r["until_source_url"]) for r in db.run_sql("SELECT until, until_source_url FROM HAS_ROLE")]

    @pytest.mark.parametrize("since", ["2020-01-01", None])
    def test_the_item_moves_its_own_day_and_another_source_does_not(self, chair, since):
        chair.run_command("MATCH ()-[r:HAS_ROLE]->() SET r.since = $s", {"s": since})
        self._states("2999-10-01", since=since)
        assert self._ends(chair) == [("2999-10-01", self.ITEM)]
        self._states("2999-12-31", url=self.OTHER, since=since)
        assert self._ends(chair) == [("2999-10-01", self.ITEM)]
        self._states(None, since=since)                          # the item says no end this time: the day stays
        assert self._ends(chair) == [("2999-10-01", self.ITEM)]

    def test_once_the_day_has_passed_it_stands(self, chair):
        self._states("2026-06-30")
        self._states("2026-09-30")
        assert self._ends(chair) == [("2026-06-30", self.ITEM)]

    def test_a_second_spell_is_not_taken_for_the_held_one(self, chair):
        """The seat still held is met before the spell that ended, although it has an end as well."""
        _upsert_role("kb", "hub", "Chairman", WD, since="2001-01-01", until="2005-12-31", source_url=self.ITEM)
        self._states("2999-10-01", since=None)
        assert sorted(self._ends(chair)) == [("2005-12-31", self.ITEM), ("2999-10-01", self.ITEM)]


class TestWhatGleifStates:
    """One active relationship of the full file ends after today: 969500OQ205K7N22KB84 by 558600TIOQCSREHPQR02, 2065."""
    P, C = "558600TIOQCSREHPQR02", "969500OQ205K7N22KB84"

    @pytest.fixture
    def held(self, it_db):
        self._active(since="2015-05-22", until="2065-05-21")
        assert self._edges(it_db) == [("direct", "2015-05-22", "2065-05-21")]
        return it_db

    def _active(self, marker="direct", **dates):
        from app.scraper.gleif_incremental import _owns_edge_upsert
        for lei in (self.P, self.C):
            _node_once(f"lei:{lei}")
        _owns_edge_upsert(f"lei:{self.P}", f"lei:{self.C}", self.C, marker, "gleif", 92, **dates)

    def _edges(self, db):
        return [(r["m"], r["since"], r["until"]) for r in db.run_sql(
            "SELECT direct_or_indirect AS m, since, until FROM OWNS ORDER BY until")]

    def test_the_record_read_again_finds_its_edge(self, held):
        self._active(since="2015-05-22", until="2065-05-21")
        self._active(since="2015-05-22", until="2070-01-01")
        assert self._edges(held) == [("direct", "2015-05-22", "2070-01-01")]

    def test_it_is_not_the_period_before(self, it_db):
        """An undated record is about the relationship that stands, not about the one that ended (GLEIF's history, written later)."""
        for lei in (self.P, self.C):
            _node_once(f"lei:{lei}")
        for since, until in (("2015-05-22", "2065-05-21"), ("2005-01-01", "2010-12-31")):
            _edge(it_db, f"lei:{self.P}", f"lei:{self.C}", since=since, until=until, direct_or_indirect="direct", source_id="gleif")
        self._active(until="2070-01-01")
        assert self._edges(it_db) == [("direct", "2005-01-01", "2010-12-31"), ("direct", "2015-05-22", "2070-01-01")]

    def test_a_relationship_that_ends_sooner_is_closed(self, held):
        from app.scraper.gleif_incremental import _close_owns
        assert _close_owns(self.P, self.C, "direct", "2026-11-30", "gleif") == 1
        assert self._edges(held) == [("direct", "2015-05-22", "2026-11-30")]
        assert _close_owns(self.P, self.C, "direct", "2026-12-15", "gleif") == 0       # over is over
        assert self._edges(held) == [("direct", "2015-05-22", "2026-11-30")]

    @pytest.mark.parametrize("gone, left", [
        ("indirect", [("direct", "2015-05-22", "2065-05-21")]),
        ("direct", [("direct", "2015-05-22", "2026-11-30"), ("indirect", "2016-01-01", None)])])
    def test_of_a_pair_stated_both_ways_the_other_half_stays(self, held, gone, left):
        from app.scraper.gleif_incremental import _close_owns
        held.run_command("MATCH ()-[r:OWNS]->() SET r.also_ultimate = true, r.ultimate_since = '2016-01-01'")
        _close_owns(self.P, self.C, gone, "2026-11-30", "gleif")
        assert sorted(self._edges(held)) == left
        assert not held.run_sql("SELECT FROM OWNS WHERE also_ultimate = true")
        assert {(r["cred"], r["url"]) for r in held.run_sql("SELECT credibility_score AS cred, source_url AS url FROM OWNS")} == {
            (92, f"https://search.gleif.org/#/record/{self.C}")}           # both halves cite the record


def _node_once(nid):
    from app.db.arcadedb import run_command, run_sql
    if not run_sql("SELECT id FROM Entity WHERE id = :i", {"i": nid}):
        run_command("CREATE (:Entity {id: $i, name: $i, type: 'company'})", {"i": nid})


class TestARouteOverAHoldingThatEndsLater:
    """`top → mid → low`, the second step held until 2999, beside `top → low`: the direct line repeats the route."""

    @pytest.fixture
    def chain(self, it_db):
        for nid in ("top", "mid", "low"):
            _node(it_db, nid, type="company")
        _edge(it_db, "top", "mid", direct_or_indirect="direct")
        _edge(it_db, "mid", "low", direct_or_indirect="direct", until=AHEAD)
        _edge(it_db, "top", "low", direct_or_indirect="indirect", until=AHEAD)
        return it_db

    def _flag(self, db):
        return db.run_command("MATCH (:Entity {id: 'top'})-[r:OWNS]->(:Entity {id: 'low'}) RETURN r.shortcut AS s")[0].get("s")

    def _end(self, db, a, b, until):
        db.run_command(f"MATCH (:Entity {{id: '{a}'}})-[r:OWNS]->(:Entity {{id: '{b}'}}) SET r.until = $u", {"u": until})

    def test_the_whole_graphs_pass(self, chain):
        from app.scraper.maintenance import mark_ownership_shortcuts
        mark_ownership_shortcuts()
        assert self._flag(chain) is True
        self._end(chain, "mid", "low", OVER)
        mark_ownership_shortcuts()
        assert not self._flag(chain)

    def test_one_pairs(self, chain):
        from app.scraper.maintenance import mark_shortcut_for_pair
        self._end(chain, "mid", "low", OVER)
        assert mark_shortcut_for_pair("top", "low") is False and not self._flag(chain)
        self._end(chain, "mid", "low", AHEAD)
        assert mark_shortcut_for_pair("top", "low") is True and self._flag(chain) is True


def test_two_entries_of_a_person_fold_their_seats_into_the_one_held(it_db):
    """`maintenance._carry_seat`: Wikidata's undated CFO is the seat that ends in 2999, not the spell of 2001."""
    from app.scraper.maintenance import _carry_seat
    _node(it_db, "hub", type="company")
    _node(it_db, "kb", "Person")
    _seat(it_db, "kb", "hub", since="2001-01-01", until="2005-12-31", credibility_score=90)
    _seat(it_db, "kb", "hub", since="2018-06-18", until=AHEAD, credibility_score=90)
    assert _carry_seat("(a:Person {id: $k})", "(t:Entity {id: $t})", {"k": "kb", "t": "hub"},
                       {"role": "CFO", "since": None, "until": None, "credibility_score": 98, "source_id": SEC, "source_url": "u"})
    seats = it_db.run_sql("SELECT since, until, source_url FROM HAS_ROLE ORDER BY since")
    assert [(s["since"], s["until"], s["source_url"]) for s in seats] == [
        ("2001-01-01", "2005-12-31", None), ("2018-06-18", AHEAD, "u")]
