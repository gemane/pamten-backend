"""The rule two sources follow when they share one OWNS edge (app.scraper.owns_merge).

Pure: no database. The writers that apply it are pinned against a real ArcadeDB
in tests/integration/test_one_owns_edge_per_pair_it.py.
"""
from app.scraper.owns_merge import (
    ANSWER_FIELDS, answer_rank, combine_since, fold, outranks, said_at, statement_rank, supersedes,
)

SEC_EX21 = {"source_id": "sec", "credibility_score": 98, "stake_percent": None,
            "filing_type": "EX-21", "source_url": "https://www.sec.gov/ex21.htm"}
PSC = {"source_id": "psc", "credibility_score": 97, "stake_percent": 75.0,
       "filing_type": "PSC", "source_url": "https://find-and-update.example.test/psc"}
GLEIF = {"source_id": "gleif", "credibility_score": 92, "stake_percent": None,
         "filing_type": "RR", "direct_or_indirect": "direct"}
OC = {"source_id": "oc", "credibility_score": 85, "stake_percent": 42.0}


class TestRank:
    def test_among_registers_a_stated_stake_beats_a_silent_list(self):
        # Exhibit 21 names a subsidiary without a number; the register says 75%.
        assert outranks(PSC, SEC_EX21)
        assert not outranks(SEC_EX21, PSC)

    def test_without_stakes_credibility_decides(self):
        assert outranks(SEC_EX21, GLEIF)
        assert not outranks(GLEIF, SEC_EX21)

    def test_a_community_number_never_displaces_a_register(self):
        assert not outranks(OC, GLEIF)
        assert outranks(GLEIF, OC)

    def test_a_tie_keeps_the_incumbent(self):
        # Strict: two equal sources re-asserting on alternate nights must not
        # flip the edge back and forth.
        assert not outranks(dict(SEC_EX21, source_id="other"), SEC_EX21)

    def test_missing_credibility_ranks_lowest(self):
        assert answer_rank({}) < answer_rank(OC)


class TestSupersedes:
    """One source's newer statement replaces its older one — the tie rule
    between sources does not apply within a source."""
    OLD = dict(PSC, source_date="2016-04-06", last_scraped_at="2025-01-01T00:00:00")
    NEW = dict(PSC, source_date="2026-10-16", last_scraped_at="2026-10-18T00:00:00")

    def test_the_same_source_s_later_snapshot_supersedes_its_earlier_one(self):
        assert supersedes(self.NEW, self.OLD)
        assert not supersedes(self.OLD, self.NEW)
        assert not outranks(self.NEW, self.OLD)          # equal rank: the fold needs the date

    def test_another_source_never_supersedes_on_the_date(self):
        other = dict(self.NEW, source_id="psc2")
        assert not supersedes(other, self.OLD)

    def test_a_better_or_worse_answer_is_outranking_not_superseding(self):
        # a stake that appeared or vanished changes the rank; `outranks` decides it
        silent_newer = dict(self.NEW, stake_percent=None)
        assert not supersedes(silent_newer, self.OLD) and outranks(self.OLD, silent_newer)

    def test_undated_statements_fall_back_to_the_scrape_time(self):
        a = dict(GLEIF, last_scraped_at="2026-01-01T00:00:00")
        b = dict(GLEIF, last_scraped_at="2026-02-01T00:00:00")
        assert supersedes(b, a) and not supersedes(a, b)
        assert said_at({}) == ("", "") and said_at(b) == ("", "2026-02-01T00:00:00")

    def test_the_same_statement_twice_supersedes_nothing(self):
        assert not supersedes(dict(self.NEW), self.NEW)

    def test_without_a_source_id_nothing_matches(self):
        assert not supersedes(dict(self.NEW, source_id=None), dict(self.OLD, source_id=None))


class TestCombineSince:
    def test_the_earliest_date_wins_and_keeps_its_basis(self):
        lower = {"since": "2013-06-30", "since_basis": "first_listed",
                 "since_source_url": "https://www.sec.gov/2013.htm"}
        stated = {"since": "2024-06-30"}
        assert combine_since(stated, lower) == lower
        assert combine_since(lower, stated) == lower

    def test_a_stated_start_before_the_bound_replaces_it(self):
        lower = {"since": "2013-06-30", "since_basis": "first_listed", "since_source_url": "u"}
        assert combine_since(lower, {"since": "1991-01-20"}) == {
            "since": "1991-01-20", "since_basis": None, "since_source_url": None}

    def test_on_the_same_day_a_stated_start_beats_the_bound(self):
        lower = {"since": "2013-06-30", "since_basis": "first_listed", "since_source_url": "u"}
        assert combine_since(lower, {"since": "2013-06-30"})["since_basis"] is None

    def test_undated_candidates_do_not_count(self):
        assert combine_since(None, {"since": None}, {"since": "2020-01-01"})["since"] == "2020-01-01"
        assert combine_since(None, {}) == {"since": None, "since_basis": None,
                                           "since_source_url": None}


class TestFold:
    def test_the_higher_source_s_answer_moves_onto_the_survivor_as_a_unit(self):
        gleif = dict(GLEIF, since="2024-06-30", last_scraped_at="2026-09-01")
        sec = dict(SEC_EX21, since="2013-06-30", since_basis="first_listed",
                   since_source_url="https://www.sec.gov/2013.htm",
                   last_scraped_at="2026-09-20")
        out = fold([gleif, sec], gleif)
        assert {f: out[f] for f in ANSWER_FIELDS} == {f: sec.get(f) for f in ANSWER_FIELDS}
        assert (out["since"], out["since_basis"]) == ("2013-06-30", "first_listed")
        assert out["last_scraped_at"] == "2026-09-20"
        assert "direct_or_indirect" not in out          # the survivor's marker stays

    def test_the_share_of_the_whole_company_goes_where_its_answer_goes(self):
        # computed from the SEC answer's count (findings item 176): on the
        # survivor it stands beside that count, or it is not there at all
        gleif = dict(GLEIF, last_scraped_at="2026-09-01")
        sec = dict(SEC_EX21, shares=38192307, company_percent=75.17, company_shares=50808158,
                   company_as_of="2026-10-30", company_partial=True, other_classes="[]", last_scraped_at="2026-09-20")
        out = fold([gleif, sec], gleif)
        assert (out["company_percent"], out["company_shares"], out["company_as_of"]) == (75.17, 50808158, "2026-10-30")
        assert (out["company_partial"], out["other_classes"]) == (True, "[]")           # … nor are the classes beside it
        # ... and a value on the edge whose answer loses does not stay behind
        assert fold([dict(gleif, company_percent=1.0), sec], dict(gleif, company_percent=1.0))["company_percent"] == 75.17

    def test_what_the_holders_own_list_says_goes_where_its_statement_goes(self):
        from app.scraper.edge_schema import OWN_LIST
        block = dict(own_list_day="2026-09-30", own_list_url="https://www.sec.gov/x", own_list_shares=400.0, own_list_percent=2.0,
                     own_list_class="COM", own_list_partial=True, own_list_why="final_report")
        assert set(block) == set(OWN_LIST)
        gleif, sec = dict(GLEIF, last_scraped_at="2026-09-01"), dict(SEC_EX21, filing_type="13G/A", stake_percent=5.0, **block)
        assert {f: fold([gleif, sec], gleif)[f] for f in OWN_LIST} == block
        old, new = dict(sec, source_date="2026-02-10"), dict(SEC_EX21, filing_type="13G/A", stake_percent=6.0, source_date="2026-11-12")
        assert {f: fold([old, new], old)[f] for f in OWN_LIST} == dict.fromkeys(OWN_LIST)

    def test_the_shares_held_go_where_their_statement_goes(self):
        # all five or none: a list's count without the day of the list, or beside another statement's own, says something nobody did
        from app.scraper.edge_schema import HELD
        held = dict(held_shares=0.0, held_percent=0.0, held_day="2026-09-30", held_url="https://www.sec.gov/x", filed_held_shares=2649195.0)
        assert set(held) == set(HELD)
        gleif, sec = dict(GLEIF, last_scraped_at="2026-09-01"), dict(SEC_EX21, filing_type="13G", stake_percent=9.99, **held)
        assert {f: fold([gleif, sec], gleif)[f] for f in HELD} == held
        old, new = dict(sec, source_date="2026-08-17"), dict(SEC_EX21, filing_type="13G/A", stake_percent=6.0, source_date="2026-11-12")
        assert {f: fold([old, new], old)[f] for f in HELD} == dict.fromkeys(HELD)

    def test_a_survivor_that_already_holds_the_answer_only_gains_what_it_lacks(self):
        psc = dict(PSC, since="2016-04-06")
        sec = dict(SEC_EX21, direct_or_indirect="direct", since=None)
        out = fold([psc, sec], psc)
        assert out == {"direct_or_indirect": "direct", "structure_basis": None}

    def test_an_inferred_marker_brings_its_basis_and_a_stated_one_none(self):
        # SEC's Exhibit 21 writer infers a marker from the filer's layout and
        # says so; GLEIF states one. The pair must stay paired when copied.
        psc = dict(PSC)
        sec = dict(SEC_EX21, direct_or_indirect="direct", structure_basis="ex21_indent")
        assert fold([psc, sec], psc) == {"direct_or_indirect": "direct",
                                         "structure_basis": "ex21_indent"}
        gleif = dict(GLEIF)
        assert "structure_basis" not in fold([gleif, sec], gleif)   # GLEIF's stated marker stays

    def test_nothing_to_do_for_edges_that_agree(self):
        a = dict(GLEIF, since="2020-01-01")
        assert fold([a, dict(a)], a) == {}

    def test_the_same_source_s_newer_statement_takes_the_answer_from_an_old_survivor(self):
        # Dev, 2026-10-18: the register's 2016 edge survived the dedup for GLEIF's
        # `direct` marker and the 2026 re-import's twin was deleted — the edge kept
        # saying "source_date 2016-04-06" (and would have kept an old stake).
        old = dict(PSC, source_date="2016-04-06", since="2016-04-06", since_basis="register_start",
                   direct_or_indirect="direct", last_scraped_at="2025-01-01T00:00:00")
        new = dict(PSC, source_date="2026-10-16", stake_percent=50.0, since="2016-04-06",
                   since_basis="register_start", last_scraped_at="2026-10-18T00:00:00",
                   source_url="https://find-and-update.example.test/psc/2026")
        out = fold([old, new], old)
        assert {f: out[f] for f in ANSWER_FIELDS} == {f: new.get(f) for f in ANSWER_FIELDS}
        assert out["last_scraped_at"] == "2026-10-18T00:00:00"
        assert "direct_or_indirect" not in out          # the marker stays with the survivor
        assert "since" not in out                       # the start is unchanged

    def test_the_record_of_an_end_goes_where_the_end_goes(self):
        # two spells closed on one day: the answer's end comes with its reason and its document,
        # and an answer without one leaves none behind
        old = dict(PSC, until="2026-04-10", until_reason="ceased", source_date="2016-04-06")
        table = dict(SEC_EX21, stake_percent=7.6, until="2026-04-10", until_reason="not_in_issuer_table",
                     until_source_url="https://www.sec.gov/def14a.htm")
        out = fold([old, table], old)
        assert (out["until_reason"], out["until_source_url"]) == ("not_in_issuer_table", "https://www.sec.gov/def14a.htm")
        assert fold([dict(table, credibility_score=90), old], dict(table, credibility_score=90))["until_source_url"] is None

    def test_a_newer_survivor_keeps_its_own_answer(self):
        old = dict(PSC, source_date="2016-04-06", last_scraped_at="2025-01-01T00:00:00")
        new = dict(PSC, source_date="2026-10-16", last_scraped_at="2026-10-18T00:00:00")
        assert fold([new, old], new) == {}

    def test_another_source_s_newer_statement_still_leaves_the_incumbent(self):
        held = dict(SEC_EX21, source_date="2016-01-01", last_scraped_at="2025-01-01T00:00:00")
        other = dict(SEC_EX21, source_id="other", source_date="2026-10-16",
                     last_scraped_at="2026-10-18T00:00:00")
        assert "source_id" not in fold([held, other], held)

    def test_a_better_ranked_source_beats_the_same_source_s_newer_statement(self):
        old = dict(GLEIF, source_date="2016-01-01")
        new = dict(GLEIF, source_date="2026-10-16")
        assert fold([old, new, dict(PSC)], old)["source_id"] == "psc"
        assert fold([old, dict(PSC), new], old)["source_id"] == "psc"

    def test_the_shortcut_mark_is_never_copied(self):
        survivor = dict(GLEIF)
        other = dict(GLEIF, source_id="gleif2", shortcut=True)
        assert "shortcut" not in fold([survivor, other], survivor)

    def test_staleness_clears_when_any_edge_is_fresh(self):
        stale = dict(GLEIF, stale=True)
        assert fold([stale, dict(SEC_EX21, stale=False)], stale)["stale"] is False


def test_a_refuted_start_never_wins_a_merge():
    # GLEIF's archive refutes a start before since_not_before (gleif_rr_history)
    from app.scraper.owns_merge import combine_since, fold
    assert combine_since({"since": "2001-07-03"}, {"since": "2026-08-01", "since_basis": "gleif_first_seen"},
                         not_before="2026-07-01")["since"] == "2026-08-01"
    survivor = {"since": "2026-08-01", "since_basis": "gleif_first_seen", "since_not_before": "2026-07-01",
                "credibility_score": 92, "source_id": "g"}
    other = {"since": "2001-07-03", "credibility_score": 92, "source_id": "g"}
    assert "since" not in fold([survivor, other], survivor)
    # and the floor travels to a survivor that lacks it
    out = fold([other, survivor], other)
    assert out["since_not_before"] == "2026-07-01" and out["since"] == "2026-08-01"


class TestBeneficialOverRecord:
    """A holder's open 13D/G is the stake; a Form 3/4 counts only what is
    registered to them (findings item 73). Galperin → MercadoLibre on dev:
    13G/A 1.7 % of 2012 and a Form 4 of 2024 on two person nodes the merge
    folded — the later date took the edge."""
    G13 = {"source_id": "sec", "credibility_score": 98, "stake_percent": 1.7,
           "filing_type": "13G/A", "source_date": "2012-12-12", "read_from": "form"}
    F4 = {"source_id": "sec", "credibility_score": 98, "stake_percent": 0.0001,
          "filing_type": "Form 4", "source_date": "2024-08-19", "read_from": "field"}

    def test_an_open_13dg_outranks_a_newer_form_4(self):
        assert outranks(self.G13, self.F4) and not outranks(self.F4, self.G13)
        assert not supersedes(self.F4, self.G13)

    def test_the_fold_keeps_the_13dg_whichever_edge_survives(self):
        assert fold([self.F4, self.G13], self.F4)["filing_type"] == "13G/A"
        assert fold([self.G13, self.F4], self.G13).get("filing_type") is None, "the survivor keeps it"

    def test_an_exited_13dg_no_longer_speaks(self):
        ended = dict(self.G13, until="2023-02-14")
        assert not outranks(ended, self.F4)
        assert outranks(self.F4, ended) or supersedes(self.F4, ended), "the rule before item 73 decides"
        same_grade = dict(ended, read_from="field")
        assert supersedes(self.F4, same_grade), "equal rank: the later statement"

    def test_a_stated_stake_and_credibility_still_come_first(self):
        assert outranks(dict(self.F4, credibility_score=99), self.G13)
        assert outranks(self.F4, dict(self.G13, stake_percent=None))

    def test_spellings(self):
        for ft in ("Form 4", "Form 3", "4", "FORM 4/A", "3/A"):
            assert statement_rank({"filing_type": ft}) == 0, ft
        for ft in ("13G/A", "SC 13D", "SCHEDULE 13G/A", "13D", "EX-21", "RR", "13F", None):
            assert statement_rank({"filing_type": ft}) == 1, ft


def test_a_groups_percentage_of_its_class_goes_with_the_statement():
    """`bloc_percent` (findings item 378): of two holdings of one filing group folded into one, the newer
    statement's — and none, where the newer one states a stake of the holder's own."""
    older = {"source_id": "sec", "credibility_score": 98, "filing_type": "13D", "source_date": "2025-12-22",
             "stake_percent": None, "bloc_percent": 39.9, "voting_shares": 6_000_000}
    newer = {**older, "filing_type": "13D/A", "source_date": "2026-05-19", "bloc_percent": 14.8, "voting_shares": 3_754_151}
    out = fold([older, newer], survivor=older)
    assert (out["bloc_percent"], out["voting_shares"], out["source_date"]) == (14.8, 3_754_151, "2026-05-19")
    alone = {**newer, "stake_percent": 6.1, "bloc_percent": None}
    assert fold([older, alone], survivor=older)["bloc_percent"] is None
