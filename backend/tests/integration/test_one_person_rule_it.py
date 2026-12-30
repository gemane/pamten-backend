"""One rule for everything that joins people (`app.same_person`, findings item
276), against a real ArcadeDB: what a writer may take for the person it writes,
and what the duplicate check says about the entries the writers leave apart.

Until 2026-12-23 every writer took any person of exactly the name: Nelson
Peltz of Trian's group and Nelson Peltz of Unilever's board were one entry or
two by the order of writing, and a UK register loaded in full would have lent
its strangers to one SEC filer in nine."""
import pytest

pytestmark = pytest.mark.integration

SEC, WD, UK = "sec-edgar", "wikidata", "ch-officers"
FILED = "2026-10-28"


@pytest.fixture
def graph(it_db):
    for eid, name in (("wen", "The Wendy's Company"), ("ulvr", "UNILEVER PLC"), ("vera", "Vera Therapeutics, Inc."),
                      ("jade", "Jade Biosciences, Inc."), ("trian", "Trian Fund Management, L.P."),
                      ("fund", "Sofinnova Venture Partners X, L.P.")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $n, type: 'company'})", {"id": eid, "n": name})
    return it_db


def _person(db, pid, name, company=None, source=UK, role="Director", **extra):
    """An entry another source wrote, with its seat."""
    db.run_command("CREATE (:Person {id: $id, full_name: $n, aliases: $a, source_id: $s})",
                   {"id": pid, "n": name, "a": extra.pop("aliases", []), "s": source})
    for k, v in extra.items():
        db.run_command(f"MATCH (p:Person {{id: $id}}) SET p.{k} = $v", {"id": pid, "v": v})
    if company:
        _seat(pid, company, source, role)
    return pid


def _seat(pid, company, source=SEC, role="Director", since=None, stated=FILED):
    from app.scraper.runner import _upsert_role
    from app.scraper.sec_writer import _upsert_role_sec
    if source == SEC:
        _upsert_role_sec(pid, company, role, source, source_date=stated, since=since, filing_type="Form 4", read_from="field")
    else:
        _upsert_role(pid, company, role, source, since=since, read_from="field")


def _sec(name, company, cik=None, seat=True, **kw):
    """The SEC's writer, and the seat its form states."""
    from app.scraper.graph_writer import _upsert_person_by_name
    pid = _upsert_person_by_name(name, source_id=SEC, sec_cik=cik, company_id=company)
    if seat:
        _seat(pid, company, **kw)
    return pid


def _group(company, *parties, day=FILED, group=None):
    """A 13D of ``parties`` [(name, cik or None, is a person)] on the company, as the scrape writes it."""
    from app.scraper import sec_writer as w
    from app.scraper.graph_writer import _upsert_entity_by_name, _upsert_person_by_name
    from app.scraper.group_members import _member_key
    ids = [_upsert_person_by_name(n, source_id=SEC, sec_cik=c, company_id=company) if person
           else _upsert_entity_by_name(name=n, entity_type="company", cik=c, source_id=SEC) for n, c, person in parties]
    gid = group or w._upsert_voting_group(company, company, [_member_key(n, c) for n, c, _ in parties], SEC)
    for pid, (_, _, person) in zip(ids, parties):
        w._upsert_group_membership(pid, gid, "Person" if person else "Entity", SEC, day)
    w._settle_group_membership(gid, day, set(ids))
    w._upsert_owns_sec(gid, company, SEC, "minority", day, None, owner_label="VotingGroup", bloc_percent=8.0)
    return gid, ids


def _people(db, name=None):
    rows = db.run_sql("SELECT id, full_name FROM Person" + (" WHERE full_name = :n" if name else ""), {"n": name} if name else {})
    return sorted(r["id"] for r in rows)


def _check(seeds=None):
    from app.person_dedup import deduplicate_high_confidence
    return deduplicate_high_confidence(apply=True, seed_ids=seeds)


def _groups():
    from app.person_dedup import scan_duplicate_groups
    return {tuple(sorted(m["id"] for m in g["members"])): g for g in scan_duplicate_groups()}


class TestAWriterKnowsAPersonByNumber:
    def test_a_namesake_elsewhere_is_not_taken(self, graph):
        """Unilever's director was written first; Trian's founder gets an entry of its own."""
        stranger = _person(graph, "choff:832LX", "Nelson Peltz", "ulvr", birth_date="1942-06")
        filer = _sec("Nelson Peltz", "wen", cik="0000928265")
        assert filer == "sec:0000928265" != stranger
        [row] = graph.run_sql("SELECT sec_cik FROM Person WHERE id = 'choff:832LX'")
        assert row["sec_cik"] is None, "the stranger got the filer's number"

    def test_neither_by_wikidata_nor_without_a_number(self, graph):
        from app.scraper.runner import _upsert_person
        _person(graph, "choff:832LX", "Nelson Peltz", "ulvr")
        assert _upsert_person("Nelson Peltz", None, None, "Q6990685", source_id=WD) == "wd:Q6990685"
        _sec("Nelson Peltz", "wen")                                       # a member block that ticks "no CIK"
        assert len(_people(graph, "Nelson Peltz")) == 3

    def test_the_number_finds_him_under_any_name_and_company(self, graph):
        first = _sec("Nelson Peltz", "wen", cik="0000928265")
        assert _sec("PELTZ NELSON", "ulvr", cik="928265") == first and len(_people(graph)) == 1

    def test_wikidatas_item_is_met_again(self, graph):
        from app.scraper.runner import _upsert_person
        first = _upsert_person("Nelson Peltz", None, None, "Q6990685", source_id=WD)
        assert _upsert_person("Nelson Peltz", None, None, "Q6990685", source_id=WD, birth_date="1942-06-24") == first
        assert graph.run_sql("SELECT birth_date FROM Person")[0]["birth_date"] == "1942-06-24"


class TestAWriterMeetsItsOwnEntry:
    def test_the_same_statement_read_again(self, graph):
        first = _sec("Nelson Peltz", "wen")
        assert _sec("Nelson Peltz", "wen") == first and _sec("Peltz Nelson", "wen") == first
        assert len(_people(graph)) == 1

    def test_and_a_later_form_gives_it_the_number(self, graph):
        first = _sec("Nelson Peltz", "wen")
        assert _sec("Nelson Peltz", "wen", cik="0000928265") == "sec:0000928265" != first
        assert _people(graph) == ["sec:0000928265"]

    def test_a_member_of_a_group_is_met_through_the_group(self, graph):
        """The company's holder is the group; the person has no line to the company."""
        _, before = _group("wen", ("Trian Fund Management, L.P.", "0001345471", False), ("Nelson Peltz", None, True))
        _, after = _group("wen", ("Trian Fund Management, L.P.", "0001345471", False), ("Nelson Peltz", None, True),
                          day="2026-11-30")
        assert before == after and len(_people(graph)) == 1

    def test_after_the_check_joined_him_with_another_source(self, graph):
        """The survivor bears Wikidata's label, the SEC's spelling is an alias, and the
        seat both state can be cited to either: the next scrape writes nobody new."""
        _person(graph, "wd:Q265852", "Tim Cook", "wen", WD, "Chairperson", wikidata_id="Q265852", aliases=["Timothy Donald Cook"])
        _sec("Timothy D Cook", "wen", role="Chairperson")
        from app.person_merge import merge_person_records
        [sec] = [p for p in _people(graph) if not p.startswith("wd:")]
        keep = merge_person_records("wd:Q265852", sec)
        assert _sec("Timothy D Cook", "wen", role="Chairperson") == keep and len(_people(graph)) == 1
        # … by the claim, where the line itself is the other source's
        graph.run_command("MATCH (p:Person)-[r:HAS_ROLE]->(e:Entity {id: 'wen'}) SET r.source_id = 'wikidata'")
        assert _sec("Timothy D Cook", "wen", role="Chairperson") == keep and len(_people(graph)) == 1

    def test_not_another_sources_entry(self, graph):
        """Joining the two is the check's: it leaves a line in the merge log."""
        _person(graph, "wd:Q265852", "Tim Cook", "wen", WD, wikidata_id="Q265852")
        assert _sec("Tim Cook", "wen") != "wd:Q265852" and len(_people(graph)) == 2

    def test_father_and_son_and_a_block_without_a_number(self, graph):
        """Nobody's when it could be either — and the same nobody on every run."""
        dad, son = _sec("John Q Public", "wen", cik="0000111111"), _sec("John Q Public", "wen", cik="0000222222")
        unnumbered = _sec("John Q Public", "wen")
        assert len({dad, son, unnumbered}) == 3
        assert _sec("John Q Public", "wen") == unnumbered and len(_people(graph)) == 3

    def test_one_person_two_blocks_of_a_cover_name(self, graph):
        """Himself and as a trustee: one party, written before the group holds the company."""
        from app.scraper import ownership_filings
        filing = {"investor_name": "Ada Trustee", "investor_cik": "0000333333", "is_individual": True, "form_type": "SCHEDULE 13D",
                  "file_date": FILED, "bloc_percent": 9.0, "ownership_type": "minority", "voting_pact": False,
                  "group_members": [{"name": "Ada Trustee", "cik": None, "type_code": "OO,IN"},
                                    {"name": "Bo Trustee", "cik": None, "type_code": "IN"},
                                    {"name": "Bo Trustee", "cik": None, "type_code": "IN"}]}
        ownership_filings._write_ownership_filings("wen", "The Wendy's Company", [filing], SEC, [])
        assert sorted(r["full_name"] for r in graph.run_sql("SELECT full_name FROM Person")) == ["Ada Trustee", "Bo Trustee"]


class TestEveryCallerSaysWhichCompany:
    """A caller that forgets the company writes everybody without a number anew on every run. With the
    duplicate check off, which would hide it: run twice, the same people."""

    @pytest.fixture(autouse=True)
    def _flags(self, monkeypatch):
        from app.config import settings
        from app.scraper import sec_filer, sec_insiders, sec_writer, sources
        for flag in ("SCRAPER_ENABLED", "SCRAPER_SEC_EDGAR_ENABLED", "SCRAPER_OPENCORPORATES_ENABLED"):
            monkeypatch.setattr(settings, flag, True)
        monkeypatch.setattr(settings, "SCRAPER_AUTODEDUP_ENABLED", False)
        monkeypatch.setattr(sources, "get_source_enabled", lambda _n: True)
        for name in ("fetch_filer_country", "fetch_filer_headquarters", "fetch_filer_website", "fetch_filer_sic"):
            monkeypatch.setattr(sec_filer, name, lambda *a, **k: None)
        monkeypatch.setattr(sec_insiders, "fetch_departures", lambda *a, **k: [])
        monkeypatch.setattr(sec_insiders, "fetch_insider_holding", lambda *a, **k: None)
        monkeypatch.setattr(sec_writer, "_group_member_cik", lambda name: None)
        monkeypatch.setattr("app.scraper.ownership_filings._person_by_record", lambda *a: False)

    def _twice(self, graph, run):
        run()
        first = _people(graph)
        run()
        assert first and _people(graph) == first
        return first

    def test_form_d(self, graph):
        from unittest.mock import patch
        from app.scraper import runner_sec_filings
        graph.run_command("MATCH (e:Entity {id: 'wen'}) SET e.sec_cik = '0000030697', e.name_normalized = 'wendys', "
                          "e.search_text = e.name")
        data = {"persons": [{"name": "Gwynne Shotwell", "roles": ["Director"]}], "jurisdiction": None, "accession": "0-26-1",
                "filing_date": FILED, "url": "https://example.com/d.xml", "form": "D"}
        with patch("app.scraper.sec_formd.latest_form_d", return_value=data):
            assert len(self._twice(graph, lambda: runner_sec_filings.run_sec_formd("The Wendy's Company", force=True))) == 1

    def test_open_corporates(self, graph):
        from unittest.mock import patch
        from app.scraper.runner_oc import run_scrape_open_corporates
        data = {"name": "Acme GmbH", "jurisdiction_code": "de", "company_number": "HRB 1", "officers": [
            {"name": "Jane Doe", "role": "director", "start_date": "2020-01-01", "end_date": None}]}
        with patch("app.scraper.open_corporates.scrape_company", return_value=data):
            assert len(self._twice(graph, lambda: run_scrape_open_corporates("Acme GmbH"))) == 1

    def _statement(self, day, *names):
        return {"investor_name": "Trian Fund Management, L.P.", "investor_cik": "0001345471", "is_individual": False,
                "form_type": "SCHEDULE 13D/A", "filing_type": "SCHEDULE 13D/A", "file_date": day, "bloc_percent": 8.0,
                "ownership_type": "minority", "voting_pact": False,
                "group_members": [{"name": n, "cik": None, "type_code": "IN"} for n in names]}

    def test_a_statement_of_a_group_and_an_older_one(self, graph):
        from app.scraper import ownership_filings
        def run():
            ownership_filings._write_ownership_filings("wen", "The Wendy's Company", [
                self._statement("2026-10-28", "Nelson Peltz", "Peter W. May"),
                self._statement("2025-07-08", "Nelson Peltz", "Edward P. Garden")], SEC, [])
        # the party only the older statement names sits on the board: the same source, the same company
        garden = _sec("Edward P. Garden", "wen", cik="0001361583")
        people = self._twice(graph, run)
        assert len(people) == 3 and garden in people
        assert len(graph.run_command("MATCH (g:VotingGroup) RETURN g.id AS id")) == 1

    def test_a_lone_persons_statement(self, graph):
        """The filer of a 13G whose number the reader did not get."""
        from app.scraper import ownership_filings
        filing = {**self._statement("2026-02-14"), "investor_name": "Seth Klarman", "investor_cik": None, "is_individual": True,
                  "form_type": "SCHEDULE 13G", "filing_type": "SCHEDULE 13G", "stake_percent": 6.1}
        assert len(self._twice(graph, lambda: ownership_filings._write_ownership_filings("wen", "The Wendy's Company", [filing], SEC, []))) == 1

    def _seats(self, graph, monkeypatch, *executives):
        from app.scraper import runner_sec, sec_edgar
        payload = {"name": "The Wendy's Company", "cik": "0000030697", "ownership_filings": [], "holdings": [], "former_names": [],
                   "lei": None, "executives": [{"source_date": FILED, "document_type": "4", **e} for e in executives]}
        monkeypatch.setattr(sec_edgar, "scrape_company", lambda *a, **k: payload)
        graph.run_command("MATCH (e:Entity {id: 'wen'}) SET e.sec_cik = '0000030697'")
        return lambda: runner_sec.run_scrape_sec_edgar("The Wendy's Company")

    def test_seats_held_and_left(self, graph, monkeypatch):
        run = self._seats(graph, monkeypatch, {"name": "Jane Seat", "role": "Director"},
                          {"name": "John Left", "role": "CFO", "former": True, "until": "2026-10-01", "since": "2021-01-01"})
        assert len(self._twice(graph, run)) == 2

    def test_a_seat_that_ends_is_closed_where_it_was_opened(self, graph, monkeypatch):
        """The person is met again, so the seat's claim gains its end and keeps the filing that opened it."""
        opened, closed = "https://example.com/form3.xml", "https://example.com/form4.xml"
        self._seats(graph, monkeypatch, {"name": "John Left", "role": "CFO", "since": "2021-01-01", "source_url": opened})()
        self._seats(graph, monkeypatch, {"name": "John Left", "role": "CFO", "former": True, "until": "2026-10-01",
                                         "since": "2021-01-01", "source_url": closed})()
        assert len(_people(graph)) == 1
        [claim] = graph.run_sql("SELECT source_url, until, until_source_url FROM Claim WHERE kind = 'role'")
        assert (claim["source_url"], claim["until"], claim["until_source_url"]) == (opened, "2026-10-01", closed)


class TestTheCheckJoinsWhatTheWritersLeaveApart:
    def test_one_name_at_one_company_is_joined_logged_and_undone(self, graph):
        """The 31 on dev the writers joined by the name: Elon Musk, Sergey Brin."""
        from app.routers.persons import merge_log, undo_merge
        from app.scraper.runner import _upsert_person
        user = {"sub": "it", "role": "admin"}
        _sec("Elon Musk", "wen", cik="0001494730", role="CEO", since="2008-10-01")
        wd = _upsert_person("Elon Musk", None, None, "Q317521", source_id=WD, birth_date="1971-06-28", aliases=["Elon Reeve Musk"])
        _seat(wd, "wen", WD, "CEO")
        done = _check()
        assert done["merged_count"] == 1 and _people(graph) == ["sec:0001494730"]
        [row] = graph.run_sql("SELECT wikidata_id, birth_date, source_id FROM Person")
        assert (row["wikidata_id"], row["birth_date"], row["source_id"]) == ("Q317521", "1971-06-28", SEC)
        # one seat, and it cites the register that states it, not the entry that was kept
        assert graph.run_command("MATCH (:Person)-[r:HAS_ROLE]->(:Entity {id: 'wen'}) RETURN r.role AS role, r.since AS since, "
                                 "r.source_id AS s, r.credibility_score AS c, r.source_date AS d") == [
            {"role": "CEO", "since": "2008-10-01", "s": SEC, "c": 98, "d": FILED}]
        [entry] = merge_log(limit=10, _=user)["entries"]
        assert "share a company" in entry["reason"]
        undo_merge(entry["snapshot_id"], _=user)
        assert _people(graph) == ["sec:0001494730", "wd:Q317521"]

    def test_a_knowledge_bases_seat_does_not_take_the_citation(self, graph):
        """The other way round: the SEC's entry is kept, Wikidata's seat folds into it."""
        from app.person_merge import merge_person_records
        _sec("Elon Musk", "wen", cik="0001494730", role="CEO", since="2008-10-01")
        _person(graph, "wd:Q317521", "Elon Musk", "wen", WD, "CEO", wikidata_id="Q317521")
        merge_person_records("sec:0001494730", "wd:Q317521")
        [seat] = graph.run_command("MATCH (:Person)-[r:HAS_ROLE]->(:Entity {id: 'wen'}) RETURN r.source_id AS s, r.since AS since")
        assert seat == {"s": SEC, "since": "2008-10-01"}

    def test_a_name_without_a_company_in_common_waits(self, graph):
        _person(graph, "choff:832LX", "Nelson Peltz", "ulvr", birth_date="1942-06")
        _sec("Nelson Peltz", "wen", cik="0000928265")
        [g] = _groups().values()
        assert g["confidence"] == "low" and _check()["merged_count"] == 0

    def test_the_company_of_his_filing_group_counts(self, graph):
        """Paul S. Levy of JLL's group and Paul S. Levy on the board of the same company."""
        _group("wen", ("Trian Fund Management, L.P.", "0001345471", False), ("Paul S Levy", None, True))
        _person(graph, "sec:0001195071", "Paul S. Levy", sec_cik="0001195071", source=SEC)
        _seat("sec:0001195071", "wen")
        assert _check()["merged_count"] == 1 and _people(graph) == ["sec:0001195071"]
        assert len(graph.run_command("MATCH (:Person)-[:MEMBER_OF]->(g:VotingGroup) RETURN g.id AS id")) == 1

    def test_so_does_a_fellow_party(self, graph):
        """James Healy is named on Vera and on Jade, each time beside the same fund."""
        fund = ("Sofinnova Venture Partners X, L.P.", "0001680200", False)
        _group("vera", fund, ("James Healy", None, True))
        _group("jade", fund, ("James Healy", None, True))
        assert len(_people(graph)) == 2                                   # the writer knows neither company's from the other
        done = _check(seeds=_people(graph))                               # as after a scrape: the scoped scan
        assert done["merged_count"] == 1 and len(_people(graph)) == 1
        assert len(graph.run_command("MATCH (:Person)-[:MEMBER_OF]->(g:VotingGroup) RETURN g.id AS id")) == 2

    def test_a_family_in_one_statement_is_not_one_person(self, graph):
        """Father and son on one cover, no numbers and no Jr.: the same company, the same fellow parties."""
        _group("wen", ("Trian Fund Management, L.P.", "0001345471", False), ("Robert A. Smith", None, True),
               ("Robert Smith", None, True))
        [g] = _groups().values()
        assert g["likely_distinct"] and "ONE statement" in g["reason"] and _check()["merged_count"] == 0

    def test_a_party_spelt_otherwise_since_is(self, graph):
        """The newer statement calls him otherwise; the first spelling was last named before it."""
        fund = ("Trian Fund Management, L.P.", "0001345471", False)
        gid, _ = _group("wen", fund, ("Mr. Raymond Debbane", None, True), day="2025-07-08")
        _group("wen", fund, ("Raymond Debbane", None, True), day="2026-02-18", group=gid)
        assert len(_people(graph)) == 2 and _check()["merged_count"] == 1

    def test_a_surname_at_a_familys_company_is_no_variant(self, graph):
        """Two names of one family group are not offered for review: what they hold or run themselves counts there."""
        _group("wen", ("Trian Fund Management, L.P.", "0001345471", False), ("Marie Smith", None, True), ("Mark Smith", None, True))
        assert _groups() == {}


class TestWhatLeavesThePairToAHuman:
    def _pair(self, graph, **father):
        _person(graph, "wd:Q7792882", "Thomas Murphy", "wen", WD, wikidata_id="Q7792882", **father)
        return _sec("Thomas Murphy", "wen", cik="0001206264", since="2022-08-01")

    def test_a_death_before_the_others_seat(self, graph):
        self._pair(graph, death_date="2022-05-25")
        [g] = _groups().values()
        assert g["confidence"] == "medium" and "died before" in g["reason"] and _check()["merged_count"] == 0

    def test_a_death_after_it_does_not(self, graph):
        self._pair(graph, death_date="2026-12-01")
        assert _check()["merged_count"] == 1

    def test_one_register_listing_both(self, graph):
        """Two officer ids without both birth months: the register gives one director several,
        and a father and his son one each."""
        _person(graph, "choff:a", "John Smith", "wen", birth_date="1950-01")
        _person(graph, "choff:b", "John Smith", "wen")
        [g] = _groups().values()
        assert g["confidence"] == "medium" and "two numbers" in g["reason"]

    def test_two_marks_or_items_stay_two(self, graph):
        _person(graph, "wd:Q1", "Thomas Murphy", "wen", WD, wikidata_id="Q1", aliases=["Thomas S. Murphy, Sr."])
        _person(graph, "sec:1", "Thomas S. Murphy, Jr.", "wen", SEC, sec_cik="1", aliases=["Thomas Murphy"])
        [g] = _groups().values()
        assert g["likely_distinct"] and "generational marks" in g["reason"]


class TestAMarkOnOneNameAndOneSeat:
    """Only one of two names carries a "Jr.": a human decides, unless the SEC and Wikidata both name the same
    open seat (the user, 2026-12-24; findings item 365)."""

    def _pair(self, graph, sec_name="Joseph Gebbia", sec_since="2022-09-25", role="Director", wiki_role="Board Member",
              wiki_since="2022-09-25", aliases=("Joseph \"Joe\" Gebbia Jr.", "Joseph Gebbia"), sec_aliases=()):
        sec = _sec(sec_name, "wen", cik="0001834171", role=role, since=sec_since)
        if sec_aliases:
            graph.run_command("MATCH (p:Person {id: $id}) SET p.aliases = $a", {"id": sec, "a": list(sec_aliases)})
        _person(graph, "wd:Q19560551", "Joe Gebbia", wikidata_id="Q19560551", source=WD, aliases=list(aliases))
        _seat("wd:Q19560551", "wen", WD, wiki_role, since=wiki_since)
        return sec

    def _waits(self, said="rule out a relative"):
        [g] = _groups().values()
        return g["confidence"] == "medium" and said in g["reason"] and _check()["merged_count"] == 0

    def test_one_seat_from_one_day_is_one_person(self, graph):
        sec = self._pair(graph)
        assert _check(seeds=[sec])["merged_count"] == 1 and len(_people(graph)) == 1        # as after a scrape
        [line] = graph.run_command("MATCH (m:MergeLog) RETURN m.reason AS reason")
        assert line["reason"].endswith("one name carries a Jr./Sr./III the other lacks, but the SEC and Wikidata both "
                                       "name the same seat: Director of The Wendy's Company")

    @pytest.mark.parametrize("sec_since, wiki_since", [
        ("2022-10-05", "2022-09-25"), ("2022-09-25", "2022-10-20"),       # the election, and the form due ten days on
        ("2012-05-30", "2012-05-00"), ("2017-11-29", "2017-00-00"),       # a month, a year: at the precision stated
        (None, "2025-00-00"),                                             # Reed Hastings: the SEC's form gives no day
    ])
    def test_the_start_dates_agree(self, graph, sec_since, wiki_since):
        self._pair(graph, sec_since=sec_since, wiki_since=wiki_since)
        assert _check()["merged_count"] == 1

    @pytest.mark.parametrize("sec_since, wiki_since", [
        ("2022-09-25", "1995-05-01"),                                     # the father's seat, never ended in Wikidata
        ("2010-06-28", "2004-00-00"),                                     # or a company listed late: not told apart
        ("2022-09-25", None), (None, None),                               # a seat of any time
    ])
    def test_or_a_human_decides(self, graph, sec_since, wiki_since):
        self._pair(graph, sec_since=sec_since, wiki_since=wiki_since)
        assert self._waits()

    def test_an_undated_form_of_a_junior_is_no_proof(self, graph):
        """The SEC files the son as "…, Jr."; the unmarked item can be the father's."""
        self._pair(graph, sec_name="Joseph Gebbia, Jr.", sec_since=None, wiki_since="1995-05-01", aliases=["Joseph Gebbia"],
                   sec_aliases=["Joseph Gebbia"])
        assert self._waits()

    def test_a_dated_one_is(self, graph):
        self._pair(graph, sec_name="Joseph Gebbia, Jr.", aliases=["Joseph Gebbia"], sec_aliases=["Joseph Gebbia"])
        assert _check()["merged_count"] == 1

    def test_another_seat_at_the_company_is_not_the_same(self, graph):
        """State Street's chairman and chief executive, one man: a human's to say."""
        self._pair(graph, role="Chairman", wiki_role="CEO")
        assert self._waits()

    def test_a_seat_that_ended_is_nobodys(self, graph):
        self._pair(graph)
        graph.run_command("MATCH (:Person {id: 'wd:Q19560551'})-[r:HAS_ROLE]->() SET r.until = '2024-01-01'")
        assert self._waits()

    @pytest.mark.parametrize("company, role, until", [
        ("wen", "Board Member", "2023-06-01"),                            # the item's own earlier term, ended
        ("wen", "CEO", None),                                             # its other seat at the company
        ("ulvr", "Board Member", None),                                   # its seat at another one
    ])
    def test_only_the_seats_own_start_counts(self, graph, company, role, until):
        """The item's open seat dates from 1995; something else of its dates from the SEC's day."""
        self._pair(graph, wiki_since="1995-05-01")
        graph.run_command("MATCH (p:Person {id: 'wd:Q19560551'}), (e:Entity {id: $e}) CREATE (p)-[:HAS_ROLE {role: $r, "
                          "since: '2022-09-25', until: $u, source_id: 'wikidata'}]->(e)", {"e": company, "r": role, "u": until})
        assert self._waits()

    def test_a_father_and_a_son_on_one_board(self, graph):
        """Two insiders file apart; the item could be either's."""
        self._pair(graph, sec_since="2022-09-25")
        _sec("Joseph Gebbia", "wen", cik="0000000007", since="2022-09-25")
        assert _check()["merged_count"] == 0

    def test_a_namesake_without_the_scans_key_counts_too(self, graph):
        """The other bearer signs as "Gebbia Joseph Jr": another key for the scan, the same seat."""
        self._pair(graph)
        _sec("Gebbia Joseph Jr", "wen", cik="0000000007", since="1999-01-01")
        assert _check()["merged_count"] == 0

    def test_who_left_the_seat_does_not(self, graph):
        self._pair(graph)
        father = _sec("Gebbia Joseph Sr", "wen", cik="0000000007", since="1999-01-01")
        graph.run_command("MATCH (:Person {id: $id})-[r:HAS_ROLE]->() SET r.until = '2020-01-01'", {"id": father})
        assert _check()["merged_count"] == 1 and len(_people(graph)) == 2

    def test_a_register_is_not_the_sec(self, graph):
        """What the user allowed is the SEC and Wikidata; a UK officer of the name waits as before."""
        _person(graph, "choff:a", "Joseph Gebbia", source=UK)
        _seat("choff:a", "wen", UK, "Director", since="2022-09-25")
        _person(graph, "wd:Q19560551", "Joe Gebbia", wikidata_id="Q19560551", source=WD, aliases=["Joseph Gebbia Jr.", "Joseph Gebbia"])
        _seat("wd:Q19560551", "wen", WD, "Board Member", since="2022-09-25")
        assert self._waits()


class TestTheOwnershipTable:
    def _node(self, name, company="wen"):
        from app.scraper.table_pass import _table_holder_node
        found = _table_holder_node(name, SEC, False, company)
        return found and (found.id, found.label)

    def test_a_row_goes_to_a_person_of_the_company(self, graph):
        chair = _sec("Nelson Peltz", "wen", cik="0000928265")
        _person(graph, "choff:832LX", "Nelson Peltz", "ulvr")             # a namesake elsewhere does not blur it
        assert self._node("Nelson Peltz") == (chair, "Person")

    def test_and_never_to_the_only_namesake_in_the_graph(self, graph):
        _person(graph, "choff:832LX", "Nelson Peltz", "ulvr")
        assert self._node("Nelson Peltz") is None
        assert self._node("Nelson Peltz", "ulvr") == ("choff:832LX", "Person")

    def test_a_row_goes_to_who_files_beside_the_company(self, graph):
        """Tempus AI and Eric Lefkofsky report their shares of Personalis together; he holds all of
        Tempus AI's Class B, no statement says so, and its own table does (findings item 367)."""
        _, (company, peltz) = _group("vera", ("The Wendy's Company", None, False), ("Nelson Peltz", None, True))
        assert company == "wen"
        assert self._node("Nelson Peltz") == (peltz, "Person")
        assert self._node("Nelson Peltz", "jade") is None and self._node("Nelson Peltz", "trian") is None
        assert self._node("Peter W. May") is None                         # the group's other party is no answer

    def test_whoever_is_tied_to_the_company_itself_goes_before(self, graph):
        """Two entries of the name: the director is the row's, not a doubt between the two."""
        chair = _sec("Nelson Peltz", "wen", cik="0000928265")
        _, (_, party) = _group("vera", ("The Wendy's Company", None, False), ("Nelson Peltz", None, True))
        assert party != chair and self._node("Nelson Peltz") == (chair, "Person")

    def test_two_fellow_parties_of_one_name_are_not_guessed(self, graph):
        for other, cik in (("vera", "0000000001"), ("jade", "0000000002")):
            _group(other, ("The Wendy's Company", None, False), ("Nelson Peltz", cik, True))
        assert len(_people(graph, "Nelson Peltz")) == 2 and self._node("Nelson Peltz") is None

    def test_a_writer_leaves_a_fellow_party_to_the_check(self, graph):
        """Which counts the same tie, and joins with a line in the log."""
        _, (_, party) = _group("vera", ("The Wendy's Company", None, False), ("Nelson Peltz", None, True))
        assert _sec("Nelson Peltz", "wen") != party
        assert _check()["merged_count"] == 1 and len(_people(graph)) == 1


def test_a_former_seat_closes_the_one_wikidata_holds_open(graph):
    """The SEC writes its own entry with the seat's end; the join carries the end over."""
    from app.scraper import runner_sec
    _person(graph, "wd:Q5", "Craig Conti", "wen", WD, "CFO", wikidata_id="Q5")
    assert runner_sec._find_person("Craig Conti", "wen", SEC) is None
    pid = _sec("Craig Conti", "wen", cik="0001800001", seat=False)
    from app.scraper.sec_writer import _upsert_role_sec
    _upsert_role_sec(pid, "wen", "CFO", SEC, source_date=FILED, since="2021-01-01", until="2026-10-01",
                     filing_type="Form 4", read_from="field")
    assert runner_sec._find_person("Craig Conti", "wen", SEC) == pid
    _check()
    assert [r["until"] for r in graph.run_command("MATCH (:Person)-[r:HAS_ROLE]->(:Entity {id: 'wen'}) RETURN r.until AS until")] \
        == ["2026-10-01"]


def test_the_end_of_a_scrape_looks_at_who_the_first_join_left(graph, monkeypatch):
    """The survivor can be an entry the scrape never touched: Wikidata's, of an earlier one."""
    from app.config import settings
    from app.scraper import graph_writer as gw
    monkeypatch.setattr(settings, "SCRAPER_AUTODEDUP_ENABLED", True)
    _person(graph, "wd:Q5", "Craig Conti", "wen", WD, wikidata_id="Q5")
    token = gw._touched_persons.set({_sec("Craig Conti", "wen")})
    try:
        assert gw.join_written_persons() == 1 and _people(graph) == ["wd:Q5"]
        assert "wd:Q5" in gw._touched_persons.get()
        monkeypatch.setattr(settings, "SCRAPER_AUTODEDUP_ENABLED", False)
        _sec("Craig Conti", "ulvr")
        assert gw.join_written_persons() == 0                             # switched off, it joins nobody
    finally:
        gw._touched_persons.reset(token)
    assert gw.join_written_persons() == 0                                 # nor outside a scrape


@pytest.mark.parametrize("through", ["run-all", "on demand"])
def test_the_seats_pass_does_not_ask_for_whom_the_check_joins_first(graph, monkeypatch, through):
    """Wikidata's officers arrive after the SEC part, and the seat holders without a holding are
    asked at EDGAR once more. Musk's Wikidata entry has none until it is joined with the SEC's."""
    from app.config import settings
    from app.scraper import ondemand, runner, runner_sec, scraper_registry
    from app.scraper.scraper_registry import ScraperSpec, register
    from app.scraper.sec_writer import _upsert_owns_sec
    asked = []

    def scrape():
        if through == "run-all":
            return runner.run_scrape_all("The Wendy's Company")
        return ondemand._run_instant_sources("The Wendy's Company", ondemand.ScrapeDecision(True, "absent", 1))

    def sec(*_):
        pid = _sec("Elon Musk", "wen", cik="0001494730", role="CEO")
        _upsert_owns_sec(pid, "wen", SEC, "minority", FILED, 12.9, owner_label="Person", filing_type="Form 4", read_from="field")
        return {"status": "ok", "cik": "0000030697", "entity_id": "wen", "company": "The Wendy's Company", "seats_asked": []}

    def wikidata(*_):
        _seat(runner._upsert_person("Elon Musk", None, None, "Q317521", source_id=WD), "wen", WD, "CEO")
        if with_another:
            _seat(runner._upsert_person("Robyn Denholm", None, None, "Q58345040", source_id=WD), "wen", WD)
        return {"status": "ok", "entity_id": "wen"}

    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_AUTODEDUP_ENABLED", True)
    monkeypatch.setattr(scraper_registry, "_registry", {})
    register(ScraperSpec("sec_edgar", sec, lambda: True, kind="instant"))
    register(ScraperSpec("wikidata", wikidata, lambda: True, kind="instant", depth_aware=True))
    monkeypatch.setattr(runner_sec, "run_sec_seat_holders",
                        lambda eid, cik, name: asked.append(sorted(runner_sec.seat_holders_without_holdings(eid))) or {"total": 0})
    with_another = False
    out = scrape()
    assert asked == [] and out["deduplication"]["merged_count"] == 1      # joined before the pass, and still counted
    assert _people(graph) == ["sec:0001494730"]
    with_another = True
    scrape()
    assert asked == [["wd:Q58345040"]]                                    # the one nobody has asked about


def test_a_peers_people_are_its_own(graph, monkeypatch):
    """The import from another server knows them by number, or as what the same server brought before."""
    from app.routers.federation import import_snapshot
    _person(graph, "choff:832LX", "Nelson Peltz", "ulvr")
    owner = {"kind": "person", "name": "Nelson Peltz"}
    snap = {"format": "owlgraph-federation", "version": 1, "entities": [{"name": "Ferguson plc", "type": "company"}],
            "persons": [{"full_name": "Nelson Peltz"}, {"full_name": "Ada Peer", "birth_date": "1950-01"},
                        {"full_name": "Ada Peer", "birth_date": "1980-05"}, {"full_name": "Bill Gates", "wikidata_id": "Q5284"}],
            "ownerships": [{"owner": owner, "owned": {"kind": "entity", "name": "Ferguson plc"}, "stake_percent": 5.0},
                           {"owner": {"kind": "person", "name": "Ada Peer"}, "owned": {"kind": "entity", "name": "Ferguson plc"}}]}
    for _ in range(2):                                                    # a second pull brings nobody new
        import_snapshot(snap, "Peer: T", 60)
        assert len(_people(graph, "Nelson Peltz")) == 2                   # the UK's, and the peer's
        assert len(_people(graph, "Ada Peer")) == 3                       # two birth dates, and the owner the snapshot leaves open
        assert len(_people(graph, "Bill Gates")) == 1
    [row] = graph.run_command("MATCH (p:Person {full_name: 'Nelson Peltz'})-[:OWNS]->(e:Entity) RETURN p.id AS id, e.name AS e")
    assert row["id"] != "choff:832LX" and row["e"] == "Ferguson plc"
