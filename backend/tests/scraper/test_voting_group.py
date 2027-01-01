"""
Identity of a 13D filing group.

The bloc belongs to the group, not to whoever filed the schedule — AB InBev's
52.3% was hanging off BRC, which merely submitted the form while nine parties
vote it. Getting the group's *identity* right is the whole difficulty: the filer
changes between amendments, and the roster changes as parties join and leave, so
neither can be an exact key.
"""
import pytest

from app.scraper.group_members import _member_key, _same_member, _split_member_key
from app.scraper.sec_writer import GroupStatement, _is_control_filing, _roster_overlap, _rosters_match, are_two_schedules, is_continued_by


def _roster(*parties):
    """(name, cik) pairs → the stored roster shape."""
    return [_member_key(n, c) for n, c in parties]


ABI = (("BRC S.a R.L.", "0001301486"), ("Stichting Anheuser-Busch InBev", None),
       ("Eugenie Patri Sebastien S.A.", None), ("Rayvax Societe d'Investissements S.A.", None),
       ("Fonds Baillet Latour CV", None), ("Fonds Voorzitter Verhelst SC", None),
       ("Jorge Paulo Lemann", None), ("Carlos Alberto da Veiga Sicupira", None),
       ("Max Van Hoegaerden Herrmann Telles", None))


class TestWhichFilingsMakeAGroup:
    """13G "shared voting power" is an asset manager aggregating across its own
    subsidiaries — State Street over Berkshire, Morgan Stanley over Embraer. Only
    a 13D is filed with control intent."""

    def test_a_13d_is_a_control_filing(self):
        assert _is_control_filing("SCHEDULE 13D") is True
        assert _is_control_filing("SCHEDULE 13D/A") is True
        assert _is_control_filing("SC 13D") is True

    def test_a_13g_is_not(self):
        assert _is_control_filing("SCHEDULE 13G") is False
        assert _is_control_filing("SCHEDULE 13G/A") is False
        assert _is_control_filing("SC 13G/A") is False

    def test_an_absent_form_type_is_not(self):
        assert _is_control_filing(None) is False
        assert _is_control_filing("") is False


class TestMemberIdentity:
    def test_a_member_keeps_both_identifiers(self):
        # Not "CIK if present, else name": EDGAR gives a CIK only to registrants
        # — one of AB InBev's nine — and pre-2024 filings carry names alone.
        # Encoded "cik|name" because the roster is stored as a node property and
        # ArcadeDB refuses a list containing maps.
        cik, name = _split_member_key(_member_key("BRC S.a R.L.", "1301486"))
        assert cik == "0001301486"
        assert name

    def test_a_member_without_a_cik_still_has_a_key(self):
        cik, name = _split_member_key(_member_key("Fonds Baillet Latour CV", None))
        assert cik is None
        assert name == "fonds baillet latour cv"

    def test_the_same_party_matches_across_the_xml_boundary(self):
        # The case a single-identifier key would miss: a CIK in a post-2024 XML
        # amendment, name only in the SGML-era one before it. AB InBev's filing
        # chain spans that boundary.
        with_cik = _member_key("BRC S.a R.L.", "1301486")
        name_only = _member_key("BRC S.à r.l.", None)
        assert _same_member(with_cik, name_only)

    def test_ciks_win_over_differing_spellings(self):
        a = _member_key("Morgan Stanley & Co. LLC", "0000895421")
        b = _member_key("MORGAN STANLEY", "895421")
        assert _same_member(a, b)

    def test_different_parties_do_not_match(self):
        assert not _same_member(_member_key("Rayvax", None),
                                _member_key("Fonds Baillet Latour CV", None))
        assert not _same_member(_member_key("A Corp", "111"), _member_key("B Corp", "222"))


class TestGroupIdentity:
    def test_the_same_roster_is_the_same_group(self):
        assert _rosters_match(_roster(*ABI), _roster(*ABI))

    def test_a_different_filer_still_matches(self):
        # The reason the filer cannot be the key: whoever submits the next
        # amendment is incidental. Order changes, membership does not.
        reordered = _roster(*(ABI[3:] + ABI[:3]))
        assert _rosters_match(_roster(*ABI), reordered)

    def test_one_party_leaving_still_matches(self):
        # A continuing agreement whose roster shifts must follow the node, not
        # orphan it and mint a replacement — which exact-set matching would do.
        assert _rosters_match(_roster(*ABI), _roster(*ABI[:-1]))

    def test_one_party_joining_still_matches(self):
        joined = ABI + (("New Party S.A.", None),)
        assert _rosters_match(_roster(*ABI), _roster(*joined))

    def test_two_blocs_sharing_one_member_stay_apart(self):
        # AB InBev really has two overlapping agreements: the Stichting sits in
        # the families' pact AND in the Altria voting agreement. One shared
        # member out of three is below the threshold, so they stay two groups.
        altria_side = _roster(("Altria Group, Inc.", "0000764180"),
                              ("Bevco Lux S.a.r.l.", None),
                              ("Stichting Anheuser-Busch InBev", None))
        assert not _rosters_match(_roster(*ABI), altria_side)

    def test_sharing_two_members_is_not_enough_on_its_own(self):
        # The ratio matters as well as the count. A nine-party bloc and a
        # five-party one sharing two members have 2/5 = 40% of the smaller
        # roster in common — two different agreements that happen to overlap,
        # not one agreement seen twice. A count-only rule merges them.
        big = _roster(*ABI)
        small = _roster(ABI[0], ABI[1], ("Outsider A", None), ("Outsider B", None),
                        ("Outsider C", None))
        assert _roster_overlap(big, small) == 2
        assert not _rosters_match(big, small)

    def test_a_single_shared_member_is_never_enough(self):
        a = _roster(("A", None), ("B", None))
        b = _roster(("A", None), ("C", None))
        assert _roster_overlap(a, b) == 1
        assert not _rosters_match(a, b)

    def test_an_empty_roster_matches_nothing(self):
        assert not _rosters_match([], _roster(*ABI))
        assert not _rosters_match(_roster(*ABI), [])

    def test_overlap_counts_each_party_once(self):
        # Two entries for one name must not inflate the count into a match.
        dup = _roster(("A", None), ("A", None), ("X", None), ("Y", None))
        other = _roster(("A", None), ("P", None), ("Q", None), ("R", None))
        assert _roster_overlap(dup, other) == 1
        assert not _rosters_match(dup, other)


class TestOneScheduleUnderAnotherFiler:
    """A group is one Schedule 13D and its amendments, whoever files them: by the days an amendment names
    (findings item 335), and by its number and the original schedule (item 383)."""

    #: Mid Penn Bancorp, 2026: Amendment No. 5 is Susan D. Hudson's, No. 6 Philip A. Norcross's
    HUDSON = _roster(("Susan D. Hudson", "0002044313"), ("General American Capital, LLC", None),
                     ("Indiana Pacific General Trust", None), ("Philip A. Norcross", None))
    NORCROSS = _roster(("Philip A. Norcross", "0001548007"), ("GAH Capital, LLC", None), ("GAH Capital Trust", None))
    NO_5 = GroupStatement("2026-03-20", HUDSON, ["2024-11-08", "2025-08-05", "2026-03-13"], 5)
    NO_6 = GroupStatement("2026-05-01", NORCROSS, ["2024-11-08", "2026-04-30"], 6)

    def test_the_next_amendment_of_a_party_of_the_last_one(self):
        assert not _rosters_match(self.HUDSON, self.NORCROSS)
        assert is_continued_by(self.NO_5, self.NO_6)
        assert not is_continued_by(self.NO_6, self.NO_5)

    def test_not_the_next_one_only(self):
        assert is_continued_by(self.NO_5, self.NO_6._replace(day="2026-11-16", continues=["2024-11-08", "2026-10-31"], amendment_no=8))

    @pytest.mark.parametrize("changed", [
        {"continues": ["2024-11-09", "2026-04-30"]},                        # another original schedule
        {"continues": []}, {"amendment_no": 5}, {"amendment_no": 4},       # … none named; the number does not go on
        {"amendment_no": None}, {"day": "2026-03-19"},                     # … not known; filed before
        {"roster": NORCROSS[1:]}], ids=str)                                # nobody shared
    def test_each_sign_is_needed(self, changed):
        assert not is_continued_by(self.NO_5, self.NO_6._replace(**changed))

    @pytest.mark.parametrize("changed", [{"continues": []}, {"amendment_no": None}], ids=str)
    def test_of_the_older_one_too(self, changed):
        assert not is_continued_by(self.NO_5._replace(**changed), self.NO_6)

    def test_the_oldest_day_is_the_original_schedules_in_whatever_order_they_stand(self):
        assert is_continued_by(self.NO_5._replace(continues=["2026-03-13", "2024-11-08"]),
                               self.NO_6._replace(continues=["2026-04-30", "2024-11-08"]))
        assert not is_continued_by(self.NO_5, self.NO_6._replace(continues=["2024-10-01", "2024-11-08"]))

    def test_two_of_a_family_with_a_company_in_both(self):
        """Mechel: Ksenia I. and Kirill I. Zyuzin each opened a schedule in December 2014, and MetHol is in both."""
        hers = GroupStatement("2016-05-12", _roster(("Ksenia I. Zyuzina", None), ("Bellasis Holdings Limited", None), ("MetHol OOO", None)),
                              ["1995-12-26", "2014-12-11"], 1)
        his = GroupStatement("2019-09-30", _roster(("Kirill I. Zyuzin", None), ("MetHol OOO", None), ("JSC COALMETBANK", None)),
                             ["1995-12-26", "2014-12-11", "2019-09-27"], 2)
        assert _roster_overlap(hers.roster, his.roster) == 1 and not is_continued_by(hers, his)
        assert is_continued_by(hers, his._replace(roster=his.roster[1:]))                      # were it filed by the company

    def test_a_day_named_needs_no_number_and_no_filer(self):
        """Bio-Rad: Norman D. Schwartz is no party of the amendment his mother filed."""
        alice = GroupStatement("2025-07-18", _roster(("Alice N. Schwartz", "0001248076"), ("A Family Trust", None)))
        norman = GroupStatement("2026-12-16", _roster(("Norman D. Schwartz", "0000940805"), ("A Family Trust", None)), ["1982-02-16", "2025-07-18"], 9)
        for no in (None, 6):
            assert is_continued_by(alice._replace(amendment_no=no), norman)
            assert not is_continued_by(alice._replace(amendment_no=no), norman._replace(roster=norman.roster[:1]))

    @pytest.mark.parametrize("no, one_schedule", [(2, False), (29, False), (30, True), (None, True)])
    def test_a_number_that_does_not_go_on_is_another_schedules(self, no, one_schedule):
        """Mechel: Igor V. Zyuzin's No. 29 and Ksenia's No. 1 were filed on one day, which her No. 2 names."""
        his = GroupStatement("2016-05-12", _roster(("Igor V. Zyuzin", None), ("Irina V. Zyuzina", None), ("MetHol OOO", None)), ["2008-07-21"], 29)
        hers = GroupStatement("2017-10-19", _roster(("Ksenia I. Zyuzina", None), ("MetHol OOO", None), ("Bonoro Limited", None)),
                              ["2014-12-11", "2016-05-12"], no)
        assert is_continued_by(his, hers) is one_schedule

    def test_a_statement_without_a_day_is_named_by_none(self):
        undated = GroupStatement("", self.HUDSON)
        assert not is_continued_by(undated, GroupStatement("2026-05-01", self.NORCROSS, ["", "2024-11-08"]))
        assert is_continued_by(self.NO_5._replace(day=""), self.NO_6) and is_continued_by(self.NO_5, self.NO_6._replace(day=""))


class TestTwoSchedulesOfOneFamily:
    """Mechel, 2022-04-27: two of a family file a statement each and sign with the same companies (findings item 394)."""

    COMPANIES = (("MetHol OOO", None), ("JSC COALMETBANK", None), ("SKYBLOCK LIMITED", None), ("YAKUTUGOL JSHC", None))
    IGOR = GroupStatement("2022-04-27", _roster(("Igor V. Zyuzin", "0001317728"), ("Irina V. Zyuzina", "0001629122"), *COMPANIES),
                          ["2008-07-21", "2022-02-10", "2022-04-27"], 54)
    KSENIA = GroupStatement("2022-04-27", _roster(("Ksenia I. Zyuzina", "0001629075"), ("Swan Agency Ltd.", None), *COMPANIES),
                            ["2014-12-11", "2022-02-10", "2022-04-27"], 26)

    @pytest.mark.parametrize("number", [26, 54, 55, None])
    def test_filed_on_one_day(self, number):
        other = self.KSENIA._replace(amendment_no=number)
        assert _rosters_match(self.IGOR.roster, other.roster)                       # by the parties they are one
        assert are_two_schedules(self.IGOR, other) and are_two_schedules(other, self.IGOR)
        assert not is_continued_by(self.IGOR, other) and not is_continued_by(other, self.IGOR)      # … and by the day each names

    @pytest.mark.parametrize("day, number, two", [
        ("2022-05-27", 27, True), ("2022-05-27", 54, True), ("2022-05-27", 55, False), ("2022-05-27", None, False),
        ("2022-02-10", 25, False), ("2022-02-10", 54, True), ("2022-02-10", 55, True), ("", 55, False)])
    def test_on_two_days_the_number_has_to_go_on(self, day, number, two):
        other = self.KSENIA._replace(day=day, amendment_no=number)
        assert are_two_schedules(self.IGOR, other) is two and are_two_schedules(other, self.IGOR) is two

    def test_not_where_one_of_the_two_signs_the_other(self):
        """Who files a schedule changes, and the one before or the next signs it: the parties decide."""
        signed_by_igor = self.KSENIA._replace(roster=self.KSENIA.roster + self.IGOR.roster[:1])
        signed_by_ksenia = self.IGOR._replace(roster=self.IGOR.roster + self.KSENIA.roster[:1])
        for a, b in ((self.IGOR, signed_by_igor), (signed_by_ksenia, self.KSENIA), (self.IGOR, self.IGOR._replace(amendment_no=55))):
            assert not are_two_schedules(a, b) and not are_two_schedules(b, a)
