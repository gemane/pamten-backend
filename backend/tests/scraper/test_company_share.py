"""A holding as a share of the whole company (`app/scraper/company_share.py`,
findings item 176). The numbers are the filings': Smith Douglas Homes'
founders on their 13Gs for September 2024 (81.2 % and 32.4 % of Class A, each
assuming his own conversion), the issuer's cover of October 2026 (8,372,261
Class A + 42,435,897 Class B), Pagaya's founders before its reverse split."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app import other_classes
from app.scraper import company_share as cs
from app.scraper.sec_shares import SharesOutstanding
from app.stake_figures import pct_of
from app.share_class import class_letter, classes_named, names_a_bundle, names_a_certificate, names_a_class, names_a_receipt

SDH = {"A": 8372261.0, "B": 42435897.0}                 # Smith Douglas Homes, 2026-10-30
CLASS_A = "Class A Common Stock, $0.0001 par value per share"


def _detail(by_class, **kw):
    return SharesOutstanding(sum(by_class.values()), "2026-10-30", by_class, **kw)


class TestTheOrdinaryClasses:
    def test_two_lettered_classes_are_the_company(self):
        assert cs.ordinary_classes(_detail(SDH)) == SDH

    def test_the_unlettered_common_share_counts_beside_a_lettered_one(self):
        by = {"": 90448984.0, "B": 5295690.0}
        assert cs.ordinary_classes(_detail(by)) == by

    def test_a_preferred_class_is_no_part_of_it(self):
        # Pagaya: Class A, Class B and Series A preferred
        by = {"A": 72739104.0, "B": 11288577.0, "SeriesAPreferredStock": 2027147.0}
        assert cs.ordinary_classes(_detail(by)) == {"A": 72739104.0, "B": 11288577.0}

    def test_one_ordinary_class_beside_preferred_shares_is_one_class(self):
        # the filed percentage already is the share of the common
        assert cs.ordinary_classes(_detail({"": 117037105.0, "PreferredStock": 324284558.0})) == {}

    def test_a_single_count_is_one_class(self):
        assert cs.ordinary_classes(SharesOutstanding(604999625.0, "2026-09-26", {})) == {}

    @pytest.mark.parametrize("kw", [{}, {"foreign": True}, {"underlying": True}])
    def test_that_there_are_several_is_known_of_every_filer(self, kw):
        # Baidu's 20-F: 2,197,993,760 Class A and 524,020,320 Class B
        by = {"A": 2197993760.0, "B": 524020320.0}
        assert cs.stated_classes(_detail(by, **kw)) == by == cs.ordinary_classes(_detail(by, **kw))
        assert cs.stated_classes(_detail({"": 1550907927.0, "PreferenceShares": 50000.0}, **kw)) == {}    # AstraZeneca

    def test_nothing_stated_is_nothing(self):
        assert cs.ordinary_classes(None) == {} and cs.stated_classes(None) == {}


class TestTheWholeCompany:
    """What a position on a manager's quarterly list is a part of."""

    @pytest.mark.parametrize("cover, whole, kw", [
        (SDH, 50808158, {}),
        ({"A": 72739104, "B": 11288577, "SeriesAPreferredStock": 2027147}, 84027681, {}),                        # Pagaya
        ({"": 117037105, "PreferredStock": 324284558}, 117037105, {}),
        ({"": 177278893, "SpecialVotingShares": 56665641}, 177278893, {"foreign": True}),                        # Ferrari
        ({"": 117037105, "PreferenceShares": 324284558}, 441321663, {"foreign": True}),                          # Inter & Co
        ({"CommonUnitsMember": 100, "OtherUnitsMember": 20}, 120, {}),             # nothing it knows: the total there is
    ])
    def test_the_shares_that_make_it(self, cover, whole, kw):
        detail = _detail({k: float(v) for k, v in cover.items()}, **kw)
        assert cs.whole_company(detail) == replace(detail, total=float(whole))

    def test_one_count_for_all_is_the_total(self):
        one = SharesOutstanding(604999625.0, "2026-09-26", {})
        assert cs.whole_company(one) is one and cs.whole_company(None) is None


class TestAForeignCompanysClasses:
    """The covers of the 20-Fs for 2025 (findings item 330): a foreign company
    names its classes as its law does, and XBRL has no letter for them."""

    @pytest.mark.parametrize("cover, classes", [
        # Inter & Co: its listed Class A stands as preference shares
        ({"": 117037105, "PreferenceShares": 324284558}, {"", "PreferenceShares"}),
        ({"": 317907301, "SpecialShares": 127771124}, {"", "SpecialShares"}),                                  # Viking
        ({"MultipleVotingShares": 51004076, "SubordinateVotingShares": 46138366},
         {"MultipleVotingShares", "SubordinateVotingShares"}),                                                 # Canada Goose
        ({"SeriesBShares": 47871844833, "SeriesDShares": 76159694921, "SeriesLShares": 76159694921, "SeriesShares": 110923532639},
         {"SeriesBShares", "SeriesDShares", "SeriesLShares", "SeriesShares"}),                                 # Televisa
        # Bladex: "F" has no share outstanding
        ({"A": 6342189, "B": 827573, "E": 30060446, "F": 0}, {"A", "B", "E"}),
        # Cemex: 14.5 bn certificates, each on two A shares and one B, are these shares again
        ({"": 14507429244, "SeriesAShares": 29016656496, "SeriesBShares": 14508328248}, {"SeriesAShares", "SeriesBShares"}),
        # Luckin: the convertible preferred is an issue, no class
        ({"A": 2158141800, "B": 136172004, "ConvertiblePreferredStock": 295384619}, {"A", "B"}),
        # GasLog Partners: common units and three issues of preference units
        ({"": 16036602, "SeriesBPreferenceUnits": 3496382, "SeriesCPreferenceUnits": 3061045, "SeriesPreferenceUnits": 5084984}, set()),
        ({"": 4268780141, "GoldenShares": 12}, set()),                                                         # Vale
        ({"": 99, "SpecialShares": 1}, {"", "SpecialShares"}),                    # one in a hundred is a class
        ({"": 991, "SpecialShares": 9}, set()),                                   # nine in a thousand are none
    ])
    def test_the_classes_a_cover_states(self, cover, classes):
        detail = _detail({k: float(v) for k, v in cover.items()}, foreign=True, underlying=True)
        assert set(cs.stated_classes(detail)) == classes == set(cs.ordinary_classes(detail))
        # a domestic company's class with a name of its own is preferred stock
        assert not set(cs.stated_classes(_detail({k: float(v) for k, v in cover.items()}))) - {"", "A", "B", "E"}

    def test_shares_that_only_vote_are_no_part_of_the_company(self):
        # Ferrari: its common shares are the whole company, and a holder of them has more or fewer votes
        ferrari = _detail({"": 177278893.0, "SpecialVotingShares": 56665641.0}, foreign=True)
        assert len(cs.stated_classes(ferrari)) == 2 and cs.ordinary_classes(ferrari) == {"": 177278893.0}

    def test_two_equal_counts_of_a_us_company_are_two_classes(self):
        by = {"": 1000000.0, "B": 1000000.0}
        assert cs.stated_classes(_detail(by)) == by
        assert cs.stated_classes(_detail(by, foreign=True)) == {}

    def test_classes_that_share_unequally_are_known_and_divide_nothing(self):
        # Sunrise: a Class B share gets a tenth of a Class A share's dividend
        sunrise = _detail({"A": 70108614.0, "B": 25805386.0}, foreign=True, unequal=True)
        assert len(cs.stated_classes(sunrise)) == 2 and cs.ordinary_classes(sunrise) == {}


@pytest.mark.parametrize("title, receipt, certificate, bundle", [
    ("American Depositary Shares, each representing 10 BD Units, without par value", True, False, True),
    ("American Depository Shares", True, False, True), ("ADR", True, False, True), ("GDSs", True, False, True),
    ("CPOs", False, True, True), ("Certificados de Participacion Ordinarios (CPOs)", False, True, True),
    ("Ordinary Participation Certificates", False, True, True),
    ("American Depositary Shares, which convert into CPOs", True, True, True),
    ("Common Units", False, False, True),
    ("Class A ordinary shares", False, False, False), ("Class ADA Shares", False, False, False), (None, False, False, False),
])
def test_what_a_title_counts(title, receipt, certificate, bundle):
    assert (names_a_receipt(title), names_a_certificate(title), names_a_bundle(title)) == (receipt, certificate, bundle)


@pytest.mark.parametrize("title, letter", [
    ("Class A Common Stock, $0.0001 par value per share", "A"),
    ("CLASS B COMMON STOCK", "B"),
    ("Class V-1 common stock", "V"),
    ("CL A", "A"), ("CL B NEW", "B"), ("CLA", "A"), ("CLASS A", "A"),      # a 13F table's titles
    ("CLO NOTES", None), ("Classic Shares", None),
    ("Common Stock", ""),
    ("Ordinary shares, par value US $0.000025 per share", ""),
    ("Series A Convertible Preferred Stock", None),
    ("Class A Preferred Units", None),
    # the Liberty companies call their classes series (findings item 350)
    ("Series C Liberty Live Common Stock, par value $0.01", "C"), ("Series A Common Stock", "A"),
    ("SERIES A LIBERTY LIVE COMMON STOCK", "A"), ("Series A Stock", "A"), ("Series B Shares", "B"),
    # … and a series of another security is no class of shares
    ("Series A", None), ("Series H", None), ("Global Medium Term Notes Series A", None), ("Series A Preferred Stock", None),
    ("Series B Junior Participating Preferred Stock", None), ("Series C Depositary Shares", None), ("iShares Series A Fund Shares", None),
    ("Series A Common Stock Warrants", ""),
    ("COM SER C", "C"), ("COM SHS SER A", "A"),                                                     # a manager's list (item 474)
    ("Warrants", None),
    (None, None),
])
def test_the_class_a_title_names(title, letter):
    assert class_letter(title) == letter


@pytest.mark.parametrize("title, named", [
    ("Class A Common Stock", True), ("class b", True), ("CL A", True), ("Common Stock", False),
    ("Classic Common Stock", False), (None, False),
    # the Liberty companies (findings item 363)
    ("Series C Liberty Live Common Stock, par value $0.01", True), ("COM SER A", True), ("Series A Preferred Stock", False),
])
def test_a_title_that_names_a_lettered_class(title, named):
    assert names_a_class(title) is named


@pytest.mark.parametrize("title, named", [
    ("Class B shares", ["Class B"]), ("CLASS A COMMON STOCK", ["Class A"]), ("Class V-1 common stock", ["Class V"]),
    ("Common Stock SH CL A", ["Class A"]), ("CLA", ["Class A"]), ("Class 1 shares", ["Class 1"]),
    ("Series C Liberty Live Group common stock, par value $0.01 per share", ["Series C"]),
    ("Class A ordinary shares, par value $0.00001 per share Class B ordinary shares, par value $0.00001 per share", ["Class A", "Class B"]),
    ("Class A Common Stock, CL A", ["Class A"]), ("COM SER C", ["Series C"]), ("Common Stock, Series A Warrants", ["Series A"]),
    ("CLASS Common Stock COMMON STOCK", []), ("Common Stock", []), ("", []), (None, []),
])
def test_the_classes_a_title_names_in_words(title, named):
    assert classes_named(title) == named


class TestTheShareOfTheWholeCompany:
    def test_a_founders_exchangeable_units_over_every_class(self):
        # Bradbury: 38,192,307 of (8,849,600 Class A + his own) = 81.2 % as
        # filed; of all 50,808,158 shares 75.17 %
        assert cs.company_percent(38192307, 81.2, None, CLASS_A, SDH) == pytest.approx(75.17, abs=0.01)

    def test_an_ordinary_holder_of_class_a_shrinks_with_it(self):
        # Conifer: 1,349,600 of 8,997,333 Class A = 15.0 %; 2.66 % of the company
        assert cs.company_percent(1349600, 15.0, 8997333, "Class A common Stock", SDH) == pytest.approx(2.66, abs=0.01)

    def test_the_stated_total_comes_before_the_implied_one(self):
        # a stated base of today's Class A passes although the percentage
        # alone would imply a base far too small
        assert cs.company_percent(1349600, 99.0, 8997333, CLASS_A, SDH) is not None
        assert cs.company_percent(1349600, 99.0, None, CLASS_A, SDH) is None

    def test_a_one_class_issuer_gets_none(self):
        assert cs.company_percent(1349600, 15.0, 8997333, "Common Stock", {}) is None

    def test_a_holding_without_a_count_gets_none(self):
        assert cs.company_percent(None, 15.0, 8997333, CLASS_A, SDH) is None
        assert cs.company_percent(0, 15.0, 8997333, CLASS_A, SDH) is None

    def test_a_holding_with_nothing_to_date_its_count_gets_none(self):
        assert cs.company_percent(1349600, None, None, CLASS_A, SDH) is None

    def test_a_count_from_before_a_reverse_split_gets_none(self):
        # Pagaya, Avital Pardo's 13D/A of 2023: 154,129,327 shares, 22.7 % —
        # a base of 679 million against 84 million shares today
        pagaya = {"A": 72739104.0, "B": 11288577.0}
        assert cs.company_percent(154129327, 22.7, None, "Class A Ordinary Shares", pagaya) is None

    def test_a_small_holder_from_before_the_reverse_split_gets_none_too(self):
        # Tiger Global, 2023: 14,097,398 shares, 2.6 % — fewer shares than
        # the company has today, and 16.8 % of them
        pagaya = {"A": 72739104.0, "B": 11288577.0}
        assert cs.company_percent(14097398, 2.6, None, "Class A Ordinary Shares", pagaya) is None

    def test_a_count_from_before_a_forward_split_gets_none(self):
        # 1,000,000 of 10,000,000 Class A then; four for one since
        assert cs.company_percent(1000000, 10.0, 10000000, CLASS_A, {"A": 40000000.0, "B": 5000000.0}) is None

    def test_the_base_is_measured_against_the_holdings_own_class(self):
        # a Class A base of 12 million is within reach of today's 8.4 million
        # Class A, and would not be of the 42 million Class B
        assert cs.company_percent(600000, 5.0, 12000000, CLASS_A, SDH) is not None
        assert cs.company_percent(600000, 5.0, 12000000, "Class B Common Stock", SDH) is None

    def test_a_title_without_a_class_is_measured_against_the_smallest(self):
        assert cs.company_percent(442480, 5.0, 8849600, "COMMON STOCK", SDH) == pytest.approx(0.87, abs=0.01)

    def test_issues_and_buy_backs_are_no_split(self):
        # the Class A count grew by half since the statement
        assert cs.company_percent(500000, 9.0, 5600000, CLASS_A, SDH) is not None

    def test_more_shares_than_the_company_has_gets_none(self):
        assert cs.company_percent(60000000, 70.0, 85000000, CLASS_A, SDH) is None


class _Covers:
    """`SharesOverTime.classes_at` with one cover for every day; ``asked``: the days."""
    def __init__(self, cover):
        self.cover, self.asked = cover, []

    def classes_at(self, day):
        self.asked.append(day)
        return self.cover


class TestASplitSince:
    """A statement's total that is none of today's counts: shares to come, or an old count."""
    URBAN_ONE = {"A": 615000.0, "B": 286183.0, "C": 204501.0, "D": 3544448.0}
    BEFORE = SharesOutstanding(45667919.0, "2025-05-08", {"A": 6498676.0, "B": 2861843.0, "C": 2045016.0, "D": 34262384.0})

    def _split(self, title, base, then, classes=None, as_of="2026-11-12", day="2025-05-01"):
        covers = _Covers(then)
        return cs._split_since({"share_class": title, "event_date": day}, base, classes or self.URBAN_ONE, as_of, covers), covers.asked

    @pytest.mark.parametrize("title, base", [
        ("Common Stock", 6545157), ("Class A Common Stock", 6545157),          # Zazove's, of 6.5 million Class A shares then
        ("Class A Common Stock", 250000)])                                     # … that there are as many of Class B today says nothing
    def test_ten_shares_have_become_one(self, title, base):
        assert self._split(title, base, self.BEFORE) == (True, ["2025-05-01"])

    @pytest.mark.parametrize("title, base, classes", [
        ("Common Stock", 3600000, None), ("Class A Common Stock", 4600000, None), ("Class A Common Stock", 450000, None),
        ("Common Stock", 800000, None), ("Common Stock", 5000000, {"": 4e6, "B": 9e6})])
    def test_one_of_todays_counts_needs_no_question(self, title, base, classes):
        assert self._split(title, base, self.BEFORE, classes) == (False, [])

    @pytest.mark.parametrize("title, base, then, classes", [
        # Walmart on Symbotic, a family on Levi Strauss: with the shares of their own that are to come
        ("Class A Common Stock, par value $0.0001", 191355446, (600e6, "2026-07-29", {"A": 115e6, "V": 485e6}), {"A": 130791113.0, "V": 474912327.0}),
        ("Class A Common Stock", 140897689, (390e6, "2026-01-22", {"A": 104e6, "B": 286e6}), {"A": 99502081.0, "B": 283967658.0})])
    def test_shares_to_come_are_no_split(self, title, base, then, classes):
        assert self._split(title, base, SharesOutstanding(*then), classes) == (False, ["2025-05-01"])

    def test_by_the_ordinary_shares_there_were(self):
        now = {"A": 50e6, "B": 1e6}
        then = {"A": 45e6, "B": 1e6, "SeriesAPreferredStockMember": 80e6}
        assert self._split("Class A Common Stock", 9e6, SharesOutstanding(126e6, "2025-04-30", then), now)[0] is False
        for one_class, split in ((126e6, True), (46e6, False)):
            assert self._split("Class A Common Stock", 9e6, SharesOutstanding(one_class, "2025-04-30", {}), now)[0] is split

    def test_nobody_knows(self):
        holding = {"share_class": "Common Stock", "source_date": "2025-05-06"}
        assert self._split("Common Stock", 6545157, None) == (False, ["2025-05-01"])
        assert cs._split_since(holding, 6545157, self.URBAN_ONE, "2026-11-12", None) is False
        for as_of, day in ((None, "2025-05-01"), ("2025-05-01", "2025-05-01"), ("2026-11-12", None)):
            assert self._split("Common Stock", 6545157, self.BEFORE, as_of=as_of, day=day) == (False, [])
        for event, day in ((None, "2025-05-06"), ("2025-05-01", "2025-05-01")):                  # … where it names none, the day it was filed
            covers = _Covers(self.BEFORE)
            assert cs._split_since({**holding, "event_date": event}, 6545157, self.URBAN_ONE, "2026-11-12T00:00:00", covers) is True
            assert covers.asked == [day]

    @pytest.mark.parametrize("now, same", [(750, False), (751, True), (1999, True), (2000, False)])
    def test_what_issues_and_buy_backs_do_to_a_count(self, now, same):
        assert cs.same_shares(1000, now) is same


class TestSharesNotIssuedYet:
    """Findings item 394: a holder's count may hold shares nobody has issued, and
    no cover counts them. The holdings are those of the rebuild of 2026-12-30:
    (count, filed percentage, day), the issuer's shares of all classes now, and
    those of the cover before the statement."""

    def _added(self, holding, now, then=None, **kw):
        count, filed, day = holding
        covers = _Covers(then and SharesOutstanding(then[0], then[1], {"A": then[0] - 1, "B": 1.0}))
        total, as_of = now
        own = (count, kw.pop("base", None) or count / filed * 100)
        added = cs._not_issued_yet({"event_date": day, **kw}, own, filed, total, as_of, covers)
        return added, pct_of(count, total + added), covers.asked

    CHARTER, IN_JUNE = (114454222.0, "2026-09-30"), (119277493.0, "2026-06-30")

    @pytest.mark.parametrize("holding, now, then, added, whole", [
        # Cox on Charter: every share it counts is a unit of Charter's holding company
        ((46153885, 28.7, "2026-09-28"), CHARTER, IN_JUNE, 46153885, 28.737),
        # Advance/Newhouse: 15,511,283 such units beside 3,136,511 shares
        ((18647794, 14.35, "2026-08-19"), CHARTER, IN_JUNE, 15495562, 14.35),
        # Cantor on Newmark: the count of the statement's own time is the nearer one
        ((44026050, 22.3, "2025-10-06"), (179494519.0, "2026-11-03"), (176707889.0, "2025-08-05"), 20718344, 21.9896),
        ((32500000, 20.3, "2026-05-26"), (154092763.0, "2026-11-04"), (148244097.0, "2026-05-04"), 11854425, 19.5845),
    ])
    def test_what_the_statements_total_has_over_all_the_shares_there_are(self, holding, now, then, added, whole):
        got, pct, asked = self._added(holding, now, then)
        assert (got, pct) == (pytest.approx(added, abs=1), pytest.approx(whole, abs=0.0001)) and asked == [holding[2]]

    def test_a_count_no_older_than_the_statement_is_the_one_of_its_day(self):
        # Infinity Natural Resources' preferred stock, which converts into Class A
        got, pct, asked = self._added((12959327, 16.97, "2026-12-01"), (63423196.0, "2026-11-05"))
        assert (round(got), pct) == (12942903, 16.97) and asked == []
        assert self._added((12959327, 16.97, "2026-11-05"), (63423196.0, "2026-11-05"))[::2] == (got, [])

    @pytest.mark.parametrize("holding, now, then, asked", [
        # LSEG on Tradeweb, Duffield on Workday: the company has bought shares back since
        ((119921521, 50.8, "2025-03-06"), (232134206.0, "2026-10-22"), (236170693.0, "2025-01-31"), True),
        ((49350689, 19.01, "2025-12-31"), (238000000.0, "2026-11-20"), (263000000.0, "2025-11-24"), True),
        # … and nobody knows how many there were
        ((119921521, 50.8, "2025-03-06"), (232134206.0, "2026-10-22"), None, True),
        # Azcárraga on Televisa: 43 billion over the 311 billion there are, and a count of 31
        ((30971938087, 8.741, "2026-06-03"), (311114767314.0, "2025-12-31"), None, False),
        # Occidental on NET Power, whose last cover before the merger counts the shell's shares
        ((89553242, 72.9, "2023-06-08"), (225102040.0, "2026-11-10"), (43127500.0, "2023-05-12"), False),
        # a total less than a hundredth above today's: the same shares on another day
        ((3500000, 11.5, "2026-10-01"), (30150000.0, "2026-09-30"), None, False),
    ])
    def test_a_total_that_says_something_else(self, holding, now, then, asked):
        assert self._added(holding, now, then)[::2] == (0.0, [holding[2]] if asked else [])

    @pytest.mark.parametrize("by_class, there_were", [
        ({"A": 90e6, "B": 10e6, "SeriesAPreferredStockMember": 3e6}, 100e6),       # preferred shares are no part of the company
        ({}, 103e6),                                                              # one class then: the shares there were
    ])
    def test_the_shares_there_were_are_the_ordinary_ones(self, by_class, there_were):
        then = _Covers(SharesOutstanding(103e6, "2026-06-30", by_class))
        got = cs._not_issued_yet({"event_date": "2026-07-01"}, (20e6, 110e6), 18.1818, 104e6, "2026-10-30", then)
        assert got == 110e6 - there_were

    def test_a_small_percentage_tells_its_total_roughly(self):
        # 0.9 % as filed may be 0.85 %, and the total 111 million or 100
        now = (100000000.0, "2026-09-30")
        assert self._added((945000, 0.9, "2026-10-01"), now)[0] == 0.0
        assert self._added((945000, 0.9, "2026-10-01"), now, base=101500000)[0] == 0.0
        assert self._added((9450000, 9.0, "2026-10-01"), now)[0] == pytest.approx(5000000)
        # 2 % may be 1.95: 97 to 103 million, and 98.2 is among them
        assert self._added((2000000, 2.0, "2026-10-01"), (98200000.0, "2026-09-30"))[0] == 0.0

    def test_a_total_a_statement_types_without_a_percentage(self):
        assert cs._not_issued_yet({"event_date": "2026-10-01"}, (20e6, 120e6), None, 104e6, "2026-09-30", None) == 16e6

    def test_a_count_divided_again_is_of_the_issuers_own_total(self):
        cox = (46153885, 28.7, "2026-09-28")
        assert self._added(cox, self.CHARTER, self.IN_JUNE, filed_stake_percent=30.1)[::2] == (0.0, [])

    @pytest.mark.parametrize("kw", [{"event_date": None}, {"event_date": ""}])
    def test_a_statement_without_a_day(self, kw):
        cox = (46153885, 28.7, None)
        assert self._added(cox, self.CHARTER, self.IN_JUNE, **kw)[::2] == (0.0, [])
        assert self._added(cox, self.CHARTER, self.IN_JUNE, **kw, source_date="2026-09-28T00:00:00")[2] == ["2026-09-28"]

    def test_its_day_is_the_one_it_speaks_of(self):
        cox = (46153885, 28.7, "2026-09-28")
        assert self._added(cox, self.CHARTER, self.IN_JUNE, source_date="2026-10-02")[2] == ["2026-09-28"]     # … not the one of its filing

    def test_without_a_count_of_the_day(self):
        own, holding = (46153885, 160814930), {"event_date": "2026-09-28"}
        assert cs._not_issued_yet(holding, own, 28.7, self.CHARTER[0], None, _Covers(None)) == 0.0
        assert cs._not_issued_yet(holding, own, 28.7, *self.CHARTER, None) == 0.0

    @pytest.mark.parametrize("held, added, whole", [
        # Jane Street on Strive, whose explanation says what it has; the same with none of them, and with all
        (5180671, 1555555, 5.2265), (0, 6736226, 5.0245), (6736226, 0, 5.2903),
    ])
    def test_the_split_a_statement_explains(self, held, added, whole):
        got, pct, asked = self._added((6736226, 5.6289, "2026-09-30"), (127331109.0, "2026-10-30"), shares=6736226, held_shares=held,
                                      filed_stake_percent=7.5)
        assert (round(got), pct, asked) == (added, pytest.approx(whole, abs=0.0001), [])

    def test_the_split_of_a_count_in_depositary_shares(self):
        # a count of 2,000 shares in 1,000 receipts, 600 of them held
        holding = {"shares": 1000, "held_shares": 600, "event_date": "2026-09-30"}
        assert cs._not_issued_yet(holding, (2000, 50000), 4.0, 50000.0, "2026-10-30", None) == 800


class TestARowOfTheCompanysOwnTable:
    """Okta's proxy of 2026 gives Todd McKinnon 84.7 % of Class B, and the graph keeps no count of the row."""
    NOW = {"A": 170_000_000.0, "B": 7_500_000.0}

    def _counts(self, then):
        return SimpleNamespace(classes_at=lambda day: self.asked.append(day) or then)

    def setup_method(self):
        self.asked = []

    def test_it_is_of_the_shares_the_class_had_on_its_day(self):
        row = {"stake_percent": 84.7, "share_class": "Class B", "event_date": "2026-04-20", "source_date": "2026-05-05"}
        then = _detail({"A": 168_000_000.0, "B": 7_688_470.0})
        assert cs._of_its_class(row, self.NOW, self._counts(then)) == pytest.approx(6_512_134, abs=1)
        assert self.asked == ["2026-04-20"]
        del row["event_date"]                                       # a table that does not say of which day it is
        cs._of_its_class(row, self.NOW, self._counts(then))
        assert self.asked[1:] == ["2026-05-05"]

    @pytest.mark.parametrize("then", [None, _detail({}), _detail({"A": 168_000_000.0, "C": 5.0e6})])
    def test_else_of_todays(self, then):
        row = {"stake_percent": 50.0, "share_class": "Class B", "event_date": "2026-04-20"}
        assert cs._of_its_class(row, self.NOW, self._counts(then)) == 3_750_000
        assert cs._of_its_class(row, self.NOW, None) == 3_750_000

    @pytest.mark.parametrize("row", [{"share_class": "Class C"}, {"share_class": None}, {"share_class": "Common Stock"},
                                     {"share_class": "Class B", "stake_percent": None}, {"share_class": "Series A Preferred Stock"}])
    def test_a_row_of_no_class_the_company_has(self, row):
        assert cs._of_its_class({"stake_percent": 50.0, "event_date": "2026-04-20", **row}, self.NOW, None) is None
        assert cs._of_its_class({"stake_percent": 50.0, "share_class": "Common Stock"}, {"": 1e6, "B": 1e5}, None) == 500_000

    def test_a_series_is_the_class_of_its_letter(self):
        """Linonia's row in Liberty Media's table of 2026: 8.8 % of "Series A"."""
        liberty = {"A": 23_991_058.0, "B": 2_381_188.0, "C": 224_427_510.0}
        assert cs._of_its_class({"stake_percent": 8.8, "share_class": "Series A"}, liberty, None) == pytest.approx(2_111_213, abs=1)


class TestTheShareOfAForeignCompany:
    """Findings item 330, the user's choice of 2026-12-31: as at a US company.
    The holdings are the ones of the rebuild of 2026-12-30, the covers those of
    the 20-Fs for 2025."""

    CHEETAH = {"A": 511244362.0, "B": 1040686985.0}
    INTER = {"": 117037105.0, "PreferenceShares": 324284558.0}
    BAIDU = {"A": 2197993760.0, "B": 524020320.0}
    FEMSA = {"BDUnits": 2015185015.0, "BUnits": 1417048500.0}
    FINV = {"A": 649742834.0, "B": 566700000.0}

    @pytest.mark.parametrize("shares, filed, base, title, classes, ratio, whole", [
        # Tencent on Cheetah Mobile, Baillie Gifford on Oddity, SoftBank on Inter & Co
        (235513048, 31.9, 738285417, "Class A ordinary shares, par value $0.000025 per share", CHEETAH, 50.0, 15.1755),
        (7336613, 21.2, 34606665, "Class A Common Stock", {"A": 46028100.0, "B": 11547000.0}, None, 12.7427),
        (60506636, 18.4655, 327673653, "Class A Common Shares, par value of $0.0000025 per share", INTER, None, 13.7103),
        # titles that name no class: Capital Research on Viking, Brandes on Bladex, First Eagle on FEMSA
        (20439594, 6.4, 319368656, "Common Stock", {"": 317907301.0, "SpecialShares": 127771124.0}, None, 4.5862),
        (1983761, 6.9, 28750159, "E Shares", {"A": 6342189.0, "B": 827573.0, "E": 30060446.0}, None, 5.3284),
        (126562126, 6.0, 2109368767, "ADR", FEMSA, None, 3.6875),
        # Exor on Ferrari: the common shares alone are the company
        (37768613, 21.3, 177317432, "Common shares, par value Euro 0.01 per share", {"": 177278893.0}, None, 21.3046),
        # BlackRock on Baidu counts shares though eight make a depositary share …
        (128640168, 5.7, 2256845053, "Class A Common Stock", BAIDU, 8.0, 4.7259),
        # … and the same holding counted in depositary shares is the same part of the company
        (16080021, 5.7, 282105632, "Class A Common Stock", BAIDU, 8.0, 4.7259),
        (16080021, 5.7, 282105632, "American depositary shares", BAIDU, 8.0, 4.7259),
        # Susquehanna on FinVolution counts shares, five to the depositary share
        (82645570, 13.5, None, "Class A Ordinary Shares, par value US$0.00001 per share", FINV, 5.0, 6.7940),
        # a depositary share may be a part of a share as well (Vipshop: a fifth)
        (50000000, 5.0, 1000000000, "ADSs", {"A": 180000000.0, "B": 15000000.0}, 0.2, 5.1282),
    ])
    def test_the_real_holdings(self, shares, filed, base, title, classes, ratio, whole):
        assert cs.company_percent(shares, filed, base, title, classes, ratio) == pytest.approx(whole, abs=0.0001)

    @pytest.mark.parametrize("shares, filed, base, title, classes", [
        # Dodge & Cox on Cemex, Cascade on FEMSA: of depositary shares, and nobody states how many shares each is
        (80187637, 5.3, 1512974283, "American Depositary Shares, which convert into CPOs", {"SeriesAShares": 29016656496.0, "SeriesBShares": 14508328248.0}),
        (27887350, 14.0, 199195357, "American Depositary Shares, each representing 10 BD Units, without par value", FEMSA),
        # a base off by more than half a doubling may be of a depositary share that is two shares
        (60000000, 6.0, 1000000000, "ADSs", {"A": 1450000000.0, "B": 100000000000.0}),
        # certificates count shares of several classes, near as the base may be to one of them
        (100, 10.0, 1000, "CPOs", {"A": 1000.0, "B": 1000.0}),
    ])
    def test_what_cannot_be_said(self, shares, filed, base, title, classes):
        assert cs.company_percent(shares, filed, base, title, classes) is None

    def test_a_receipt_near_its_class_is_one_share(self):
        assert cs.company_percent(60000000, 6.0, 1000000000, "ADSs", {"A": 1400000000.0, "B": 600000000.0}) == 3.0

    def test_a_ratio_counts_only_where_it_brings_the_base_near(self):
        # FinVolution's Class A read three times as large: five shares each are nearer, and still off by 1.6
        a = "Class A Ordinary Shares, par value US$0.00001 per share"
        assert cs.company_percent(82645570, 13.5, None, a, {"A": 1866185668.0, "B": 566700000.0}, 5.0) is None
        # a title that names receipts, and neither one share nor two fit; one that names none is judged like a US holder's
        classes = {"A": 600.0, "B": 4000.0}
        assert cs.company_percent(100, 10.0, 1000, "ADSs", classes, 2.0) is None
        assert cs.company_percent(100, 10.0, 1000, "Class A ordinary shares", classes, 2.0) == pytest.approx(2.1739)

    def test_a_ratio_changes_nothing_where_the_count_is_of_shares(self):
        # ZTO: one share to the depositary share
        zto = {"A": 590068133.0, "B": 206100000.0}
        assert cs.company_percent(211089947, 26.0, None, "Class A ordinary shares", zto, 1.0) == \
            cs.company_percent(211089947, 26.0, None, "Class A ordinary shares", zto)

    @pytest.mark.parametrize("ratio", [None, 0.0])
    def test_no_ratio_is_none(self, ratio):
        assert cs.company_percent(128640168, 5.7, 2256845053, "Class A Common Stock", self.BAIDU, ratio) == pytest.approx(4.7259)


class TestClassesOfUnequalWeight:
    """Berkshire Hathaway: one Class A share is 1,500 Class B. The covers do
    not say so; the 13F positions on dev do — 59 of Class A at a median
    $747,005 a share, 152 of Class B at $498."""

    def _pos(self, title, shares, usd):
        return {"share_class": title, "shares": shares, "value_usd": usd}

    def test_two_classes_at_very_different_prices_are_not_one_share(self):
        assert cs.unequal_classes([self._pos("CL A", 101, 75447505), self._pos("CL B NEW", 599, 298302)]) is True

    def test_classes_that_convert_one_for_one_trade_alike(self):
        # Alphabet's Class A and Class C
        assert cs.unequal_classes([self._pos("CL A", 1000, 175000), self._pos("CAP STK CL C", 1000, 176500)]) is False

    def test_the_median_of_a_class_decides_not_one_odd_position(self):
        rows = [self._pos("CL A", 10, 5000), self._pos("CL A", 10, 5100), self._pos("CL A", 10, 900000),
                self._pos("CL B", 10, 5050)]
        assert cs.unequal_classes(rows) is False

    def test_one_priced_class_says_nothing(self):
        assert cs.unequal_classes([self._pos("CL A", 101, 75447505), self._pos("CL A", 4, 2988020)]) is False

    def test_a_holding_without_a_market_value_says_nothing(self):
        # a 13G states a count and no value
        rows = [self._pos("Class A Common Stock", 38192307, None), self._pos("Class B Common Stock", 100, 5000)]
        assert cs.unequal_classes(rows) is False

    def test_a_holding_of_both_classes_is_no_witness(self):
        """Findings item 340: a 13F holding of both classes stands between
        their prices — Morgan Stanley's at $520 a share. Read as Class A, 152
        of them made Berkshire's classes look alike."""
        both = [self._pos("CL A, CL B NEW", 27493279, 14294203673)] * 5
        apart = [self._pos("CL A", 101, 75447505), self._pos("CL B NEW", 599, 298302)]
        assert cs.unequal_classes([*both, *apart]) is True
        assert cs.unequal_classes([*both, self._pos("CL B NEW", 100, 5)]) is False
        # one class named twice is one class
        assert cs.unequal_classes([self._pos("CL A, CLASS A", 101, 75447505), apart[1]]) is True

    def test_a_title_that_names_no_letter_is_no_class_of_its_own(self):
        assert cs.unequal_classes([self._pos("COM", 100, 50000), self._pos("CL B NEW", 100, 5)]) is False


ONE = SharesOutstanding(1e6, "2026-09-26", {})


class TestWhereTheCountsComeFrom:
    def test_the_cover_is_read_when_the_first_answer_names_no_class(self):
        # Symbotic: the concept API states one number; its holders name Class A
        asked = []

        def detail(cik):
            return SharesOutstanding(604999625.0, "2026-09-26", {})

        def cover(cik):
            asked.append(cik)
            return _detail({"A": 129873381.0, "V": 475126244.0})
        classes, stated, read = cs._classes_of("0001837240", True, detail, cover)
        assert asked == ["0001837240"] and set(classes) == {"A", "V"} and read.as_of == "2026-10-30" and stated == 2

    def test_a_20f_filers_cover_is_read_too(self):
        # the concept API states one number for some of them as well
        counts = {"A": 2197993760.0, "B": 524020320.0}
        cover = _detail(counts, foreign=True, underlying=True)
        assert cs._classes_of("1", True, lambda c: SharesOutstanding(2.7e9, "2025-12-31", {}, foreign=True),
                              lambda c: cover) == (counts, 2, cover)
        assert cs._classes_of("1", True, lambda c: cover, None) == (counts, 2, cover)

    def test_the_classes_nothing_can_be_divided_by_are_counted(self):
        cover = _detail({"A": 1025164562.0, "B": 204338749.0}, foreign=True, unequal=True)       # Wise
        assert cs._classes_of("1", True, lambda c: cover, None) == ({}, 2, cover)

    def test_no_cover_is_read_for_an_issuer_whose_holders_name_none(self):
        def cover(cik):
            raise AssertionError("not asked")
        assert cs._classes_of("1", False, lambda c: ONE, cover) == ({}, None, ONE)

    def test_a_cover_that_cannot_be_read_leaves_the_first_answer(self):
        assert cs._classes_of("1", True, lambda c: ONE, lambda c: None) == ({}, None, ONE)

    def test_a_per_class_first_answer_needs_no_second_read(self):
        def cover(cik):
            raise AssertionError("not asked")
        assert cs._classes_of("1", True, lambda c: _detail(SDH), cover) == (SDH, 2, _detail(SDH))

    def test_an_issuer_nothing_is_stated_for(self):
        assert cs._classes_of("1", False, lambda c: None, lambda c: None) == ({}, None, None)
        assert cs._classes_of("1", True, lambda c: None, None, lambda c: None) == ({}, None, None)

    def test_a_count_too_old_to_divide_by_still_says_how_many_classes_there_are(self):
        # Fang Holdings: its last 20-F is for 2024
        fang = _detail({"A": 66020679.0, "B": 24336650.0}, foreign=True, underlying=True)
        assert cs._classes_of("0001294404", True, lambda c: None, None, lambda c: fang) == ({}, 2, None)

        def last(cik):
            raise AssertionError("not asked")
        assert cs._classes_of("1", True, lambda c: ONE, lambda c: None, last) == ({}, None, ONE)    # a current count of one class


ZILLOW = {"A": 41398278.0, "B": 6217447.0, "C": 177904929.0}                  # its cover of October 2026; Class B is the founders'
A, C = "Class A Common Stock, par value $0.0001 per share", "Class C Capital Stock, par value $0.0001 per share"


def _told(*rows):
    return other_classes.encode([{"class": title, "shares": shares, **more} for title, shares, more in rows])


class TestWhatAHolderHasOfTheOtherClasses:
    """Findings item 474: Capital World reports 5,379,613 Class A of Zillow, and its list names 12,853,905 Class C."""
    DETAIL = _detail(ZILLOW, listed=(("A", A), ("C", C)))

    @pytest.mark.parametrize("title, number, said, meant", [
        (A, None, None, {"A"}), ("Common Stock", "98954M200", None, {"C"}), ("Common Stock", "1", None, set()),
        ("Common Stock", None, other_classes.encode([{"class": A, "own": True}]), {"A"}),                      # by the holder's own list
        ("Common Stock", "98954M200", other_classes.encode([{"class": A, "own": True}]), {"C"})])
    def test_which_class_its_statement_is_about(self, title, number, said, meant):
        e = {"share_class": title, "cover_cusip": number, other_classes.PROP: said}
        assert other_classes.meant(e, {"98954M200": "C"}, ZILLOW) == meant

    @pytest.mark.parametrize("said, meant, beside", [
        (None, {"A"}, 0), (_told((C, 12853905, {})), {"A"}, 12853905), (_told((C, 0, {})), {"A"}, 0),
        (_told((C, 12853905, {}), ("Class B Common Stock", 5, {})), {"A"}, 12853910),
        (_told((C, 12853905, {})), {"C"}, 0),                       # the statement is about that one by now
        (_told((C, 12853905, {})), {"A", "C"}, 0),
        (_told(("Class K Common Stock", 7, {})), {"A"}, 0),         # a class the cover counts no more
        (_told((C, 12853905, {}), ("Class B Common Stock", 5, {"form": "13D"})), {"A"}, 12853910),             # by its list and another 13D
        (_told(("Class B Common Stock", 5, {"form": "13D", "counted": True})), {"A"}, 0),                      # which its own count has already
    ])
    def test_what_the_list_names_of_them_is_added(self, said, meant, beside):
        assert cs._beside({other_classes.PROP: said}, meant, ZILLOW) == beside

    @pytest.mark.parametrize("said, meant, at_least", [
        (None, {"A"}, True), (None, {"C"}, True), (None, {"A", "C"}, False),
        (_told((C, 12853905, {})), {"A"}, False), (_told((C, 0, {})), {"A"}, False),
        (_told((C, 12853905, {"partial": True})), {"A"}, True),
        (None, set(), True), (_told((C, 5, {})), set(), False),      # about one of the two, and C is the largest
    ])
    def test_what_nobody_says_makes_it_an_at_least(self, said, meant, at_least):
        """The founders' Class B cannot be bought, and is asked for nowhere."""
        assert cs._leaves_out({"filing_type": "13G/A", other_classes.PROP: said}, meant, self.DETAIL, ZILLOW) is at_least

    def test_where_there_is_nothing_to_leave_out(self):
        e = {"filing_type": "13G"}
        assert cs._leaves_out(e, {"A"}, _detail(ZILLOW, listed=(("A", A),)), ZILLOW) is False              # one class that is traded
        assert cs._leaves_out(e, {"A"}, _detail(ZILLOW), ZILLOW) is False and cs._leaves_out(e, {"A"}, None, {}) is False
        assert cs._leaves_out({"filing_type": "13F"}, {"A"}, self.DETAIL, ZILLOW) is False                 # a list names them all
        assert cs._leaves_out(e, {"A"}, self.DETAIL, ZILLOW, {"C"}) is False                               # another line of its own has it

    def test_a_class_that_is_next_to_nothing_is_left_out_without_a_word(self):
        """Molson Coors' Class A trades, and is 1.5 % of the company."""
        coors = {"A": 2563034.0, "B": 173017657.0}
        detail = _detail(coors, listed=(("A", "Class A Common Stock"), ("B", "Class B Common Stock")))
        assert cs._leaves_out({"filing_type": "13G"}, {"B"}, detail, coors) is False
        assert cs._leaves_out({"filing_type": "13G"}, {"A"}, detail, coors) is True
        assert cs._leaves_out({"filing_type": "13G"}, set(), detail, coors) is False

    def test_two_groups_of_one_family_speak_for_each_other(self):
        """Bio-Rad: a line for the Schwartz family's Class A and one for its Class B."""
        a, b, other, old = ({"rid": r, "parties": p} for r, p in (("#1", ["1|DOE"], ), ("#2", ["2|ROE", "1|DOE"]), ("#3", ["3|POE"]),
                                                                  ("#4", ["3|POE"])))
        standing, about = [a, b, other, {**old, "stale": True}, {"rid": "#5"}], {"#1": {"A"}, "#2": {"B"}, "#3": {"A"}, "#4": {"B"}, "#5": {"B"}}
        assert [cs._sisters(e, standing, about) for e in standing] == [{"B"}, {"A"}, set(), {"A"}, set()]

    def test_the_newest_count_is_asked_per_class_where_there_may_be_several(self):
        one = SharesOutstanding(2.2e8, "2026-10-31", {})
        assert cs.newest_count("1", False, lambda c: one, lambda c: self.DETAIL) is one
        assert cs.newest_count("1", True, lambda c: one, lambda c: self.DETAIL) is self.DETAIL
        assert cs.newest_count("1", True, lambda c: one, lambda c: None) is one and cs.newest_count("1", True, lambda c: None, None) is None
