"""A holding as a share of the whole company (`app/scraper/company_share.py`,
findings item 176). The numbers are the filings': Smith Douglas Homes'
founders on their 13Gs for September 2024 (81.2 % and 32.4 % of Class A, each
assuming his own conversion), the issuer's cover of October 2026 (8,372,261
Class A + 42,435,897 Class B), Pagaya's founders before its reverse split."""
import pytest

from app.scraper import company_share as cs
from app.scraper.sec_shares import SharesOutstanding
from app.share_class import class_letter, names_a_class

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

    def test_one_ordinary_class_beside_preference_shares_is_one_class(self):
        # Inter & Co: the filed percentage already is the share of the common
        assert cs.ordinary_classes(_detail({"": 117037105.0, "PreferenceShares": 324284558.0})) == {}

    def test_a_single_count_is_one_class(self):
        assert cs.ordinary_classes(SharesOutstanding(604999625.0, "2026-09-26", {})) == {}

    @pytest.mark.parametrize("kw", [{"foreign": True}, {"underlying": True}])
    def test_a_20f_filer_is_left_out(self, kw):
        # its holders count depositary shares, the cover counts shares
        assert cs.ordinary_classes(_detail({"": 90448984.0, "B": 5295690.0}, **kw)) == {}

    @pytest.mark.parametrize("kw", [{}, {"foreign": True}, {"underlying": True}])
    def test_that_there_are_several_is_known_of_every_filer(self, kw):
        # Baidu's 20-F: 2,197,993,760 Class A and 524,020,320 Class B
        by = {"A": 2197993760.0, "B": 524020320.0}
        assert cs.stated_classes(_detail(by, **kw)) == by
        assert cs.stated_classes(_detail({"": 1550907927.0, "PreferenceShares": 50000.0}, **kw)) == {}    # AstraZeneca

    def test_nothing_stated_is_nothing(self):
        assert cs.ordinary_classes(None) == {} and cs.stated_classes(None) == {}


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
    ("Warrants", None),
    (None, None),
])
def test_the_class_a_title_names(title, letter):
    assert class_letter(title) == letter


@pytest.mark.parametrize("title, named", [
    ("Class A Common Stock", True), ("class b", True), ("CL A", True), ("Common Stock", False),
    ("Classic Common Stock", False), (None, False),
])
def test_a_title_that_names_a_lettered_class(title, named):
    assert names_a_class(title) is named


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


class TestWhereTheCountsComeFrom:
    def test_the_cover_is_read_when_the_first_answer_names_no_class(self):
        # Symbotic: the concept API states one number; its holders name Class A
        asked = []

        def detail(cik):
            return SharesOutstanding(604999625.0, "2026-09-26", {})

        def cover(cik):
            asked.append(cik)
            return _detail({"A": 129873381.0, "V": 475126244.0})
        classes, as_of, stated = cs._classes_of("0001837240", True, detail, cover)
        assert asked == ["0001837240"] and set(classes) == {"A", "V"} and as_of == "2026-10-30" and stated == 2

    def test_a_20f_filers_cover_is_read_too_and_its_classes_are_only_counted(self):
        # the concept API states one number for some of them as well; nothing can be divided by the cover's
        counts = {"A": 2197993760.0, "B": 524020320.0}
        assert cs._classes_of("1", True, lambda c: SharesOutstanding(2.7e9, "2025-12-31", {}, foreign=True),
                              lambda c: _detail(counts, foreign=True, underlying=True)) == ({}, "2026-10-30", 2)
        assert cs._classes_of("1", True, lambda c: _detail(counts, foreign=True, underlying=True), None) == ({}, "2026-10-30", 2)

    def test_no_cover_is_read_for_an_issuer_whose_holders_name_none(self):
        def cover(cik):
            raise AssertionError("not asked")
        assert cs._classes_of("1", False, lambda c: SharesOutstanding(1e6, "2026-09-26", {}), cover) == ({}, "2026-09-26", None)

    def test_a_cover_that_cannot_be_read_leaves_the_first_answer(self):
        assert cs._classes_of("1", True, lambda c: SharesOutstanding(1e6, "2026-09-26", {}), lambda c: None) == ({}, "2026-09-26", None)

    def test_a_per_class_first_answer_needs_no_second_read(self):
        def cover(cik):
            raise AssertionError("not asked")
        assert cs._classes_of("1", True, lambda c: _detail(SDH), cover) == (SDH, "2026-10-30", 2)

    def test_an_issuer_nothing_is_stated_for(self):
        assert cs._classes_of("1", False, lambda c: None, lambda c: None) == ({}, None, None)
