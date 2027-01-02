"""Shares outstanding (app/scraper/sec_shares.py): the denominator is dated and per class.

Part of test_sec_edgar.py until 2026-11-25, when sec_edgar.py was split into modules."""
import dataclasses
import re
from unittest.mock import patch

import pytest

from app.scraper import sec_shares


class TestTheDenominatorIsDatedAndPerClass:
    # the plain-tag series Berkshire stopped keeping in 2011
    OLD = {"units": {"shares": [{"end": "2010-07-30", "val": 976414}, {"end": "2011-04-29", "val": 941481}]}}
    FRESH = {"units": {"shares": [{"end": "2026-06-30", "val": 15_000_000_000}]}}

    def test_a_series_that_stopped_is_not_the_current_count(self):
        from app.scraper import sec_client, sec_shares
        cover = sec_shares.SharesOutstanding(1_408_523_611.0, "2026-07-29", {"A": 488_450.0, "B": 1_408_035_161.0})
        with patch.object(sec_client, "_get", return_value=self.OLD), \
             patch.object(sec_shares, "_shares_outstanding_from_cover", return_value=cover) as fromcover:
            d = sec_shares.fetch_shares_outstanding_detail("0001067983", on="2026-10-10")
        assert d == cover and fromcover.called
        assert sec_shares.unbundled_total(d) == 1_408_523_611.0        # the 13F path's bare total: the classes summed

    def test_a_fresh_series_is_taken_as_it_was(self):
        from app.scraper import sec_client, sec_shares
        with patch.object(sec_client, "_get", return_value=self.FRESH), \
             patch.object(sec_shares, "_shares_outstanding_from_cover") as fromcover:
            d = sec_shares.fetch_shares_outstanding_detail("0000320193", on="2026-10-10")
        assert d == sec_shares.SharesOutstanding(15_000_000_000.0, "2026-06-30", {}) and not fromcover.called

    def test_the_floor_is_fifteen_months_before_the_day_asked_for(self):
        from app.scraper import sec_client, sec_shares
        assert sec_shares._freshness_floor("2026-10-10") == "2025-07-17"
        # the same 2011 value IS current when asked about from 2011
        with patch.object(sec_client, "_get", return_value=self.OLD), \
             patch.object(sec_shares, "_shares_outstanding_from_cover") as fromcover:
            d = sec_shares.fetch_shares_outstanding_detail("0001067983", on="2011-08-01")
        assert d.total == 941481.0 and not fromcover.called

    def test_the_cover_tells_the_classes_apart_by_their_contexts(self):
        from app.scraper.sec_shares import cover_counts
        html = """<xbrli:context id="C_a"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001067983</xbrli:identifier>
          <xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassAMember</xbrldi:explicitMember></xbrli:segment>
          </xbrli:entity><xbrli:period><xbrli:instant>2026-07-29</xbrli:instant></xbrli:period></xbrli:context>
          <xbrli:context id="C_b"><xbrli:entity><xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassBMember</xbrldi:explicitMember></xbrli:segment>
          </xbrli:entity><xbrli:period><xbrli:instant>2026-07-29</xbrli:instant></xbrli:period></xbrli:context>"""
        d = cover_counts({"C_a": 488_450.0, "C_b": 1_408_035_161.0}, html)
        assert d.by_class == {"A": 488_450.0, "B": 1_408_035_161.0}
        assert d.total == 1_408_523_611.0 and d.as_of == "2026-07-29"

    def test_a_single_class_cover_is_an_unclassed_count(self):
        from app.scraper.sec_shares import cover_counts
        html = '<context id="c1"><entity><identifier>1</identifier></entity><period><instant>2026-03-31</instant></period></context>'
        d = cover_counts({"c1": 15_000_000_000.0}, html)
        assert d.by_class == {} and d.total == 15_000_000_000.0 and d.as_of == "2026-03-31"
        assert cover_counts({}, html) is None

    # Trimmed from Toast's 10-Q for 2026-06-30 (tost-20260630.htm): the cover
    # states millions, `scale="6"`.
    TOAST = (
        '<xbrli:context id="c-2"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001650164</xbrli:identifier>'
        '<xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassAMember</xbrldi:explicitMember>'
        '</xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-07-30</xbrli:instant></xbrli:period></xbrli:context>'
        '<xbrli:context id="c-3"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0001650164</xbrli:identifier>'
        '<xbrli:segment><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassBMember</xbrldi:explicitMember>'
        '</xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-07-30</xbrli:instant></xbrli:period></xbrli:context>'
        '<td><ix:nonFraction unitRef="shares" contextRef="c-2" decimals="-6" name="dei:EntityCommonStockSharesOutstanding" scale="6" id="f-24">514</ix:nonFraction></td>'
        '<td><ix:nonFraction unitRef="shares" contextRef="c-3" decimals="-6" name="dei:EntityCommonStockSharesOutstanding" scale="6" id="f-25">64</ix:nonFraction></td>')

    def test_a_scaled_cover_figure_is_multiplied_out(self):
        """Read as written, a Toast director's 3,566 shares were 693.77 % of
        Class A, the database refused the edge and the whole scrape failed."""
        from app.scraper.sec_insiders import stake_for
        from app.scraper.sec_shares import cover_counts, cover_facts
        assert cover_facts(self.TOAST) == {"c-2": 514_000_000.0, "c-3": 64_000_000.0}
        d = cover_counts(cover_facts(self.TOAST), self.TOAST)
        assert d.by_class == {"A": 514_000_000.0, "B": 64_000_000.0} and d.as_of == "2026-07-30"
        pick = stake_for({"Class A Common Stock": 3566.0}, d)
        assert pick["stake_percent"] == 0.0007 and pick["shares_outstanding"] == 514_000_000.0

    def test_more_shares_than_the_class_has_is_no_percentage(self):
        from app.stake_figures import pct_of
        from app.scraper.sec_insiders import stake_for
        assert pct_of(3566.0, 514.0) is None
        assert pct_of(514.0, 514.0) == 100.0
        pick = stake_for({"Class A Common Stock": 3566.0}, {"total": 578.0, "as_of": "2026-07-30",
                                                             "by_class": {"A": 514.0, "B": 64.0}})
        assert pick["stake_percent"] is None and pick["shares_owned"] == 3566.0

    def test_an_unscaled_or_decimal_figure_reads_as_written(self):
        from app.scraper.sec_shares import cover_facts
        tag = '<ix:nonFraction contextRef="c1" name="dei:EntityCommonStockSharesOutstanding"{}>{}</ix:nonFraction>'
        assert cover_facts(tag.format("", "1,408,035,161")) == {"c1": 1_408_035_161.0}
        assert cover_facts(tag.format(' scale="9"', "13.18")) == {"c1": 13_180_000_000.0}
        assert cover_facts(tag.format(' scale="0"', "941,481")) == {"c1": 941_481.0}


def _ctx(cid: str, member: str | None, day: str, axis: str = "ifrs-full:ClassesOfShareCapitalAxis") -> str:
    seg = (f'<xbrli:segment><xbrldi:explicitMember dimension="{axis}">{member}</xbrldi:explicitMember></xbrli:segment>'
           if member else "")
    return (f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">1</xbrli:identifier>'
            f'{seg}</xbrli:entity><xbrli:period><xbrli:instant>{day}</xbrli:instant></xbrli:period></xbrli:context>')


def _fact(cid: str, figure: str) -> str:
    return f'<ix:nonFraction unitRef="shares" contextRef="{cid}" name="dei:EntityCommonStockSharesOutstanding">{figure}</ix:nonFraction>'


class TestOnlyThisIssuersClasses:
    """A cover fact counts when it is a class of this issuer's shares (findings
    item 329). The contexts are the real covers': Lamar Advertising's 10-K of
    2026-02-20, PPL's and Service Corporation's 10-Q of 2026-10, ZKH's, Baozun's
    and Amer Sports' 20-F for 2025, Mechel's for 2021, Excelerate's 10-Q."""
    US = "us-gaap:StatementClassOfStockAxis"

    @staticmethod
    def _counts(*facts, foreign=False):
        from app.scraper.sec_shares import cover_counts, cover_facts
        html = "".join(_ctx(f"c{i}", member, "2026-10-30", axis) + _fact(f"c{i}", figure)
                       for i, (figure, axis, member) in enumerate(facts))
        return cover_counts(cover_facts(html), html, foreign=foreign)

    def test_a_co_registrants_shares_are_no_class_of_the_parent(self):
        d = self._counts(("86,910,542", self.US, "us-gaap:CommonClassAMember"), ("14,420,085", self.US, "us-gaap:CommonClassBMember"),
                         ("100", "srt:ConsolidatedEntitiesAxis", "lamr:LamarMediaCorporationAndSubsidiariesMember"))
        assert d.by_class == {"A": 86_910_542.0, "B": 14_420_085.0} and d.total == 101_330_627.0

    def test_the_subsidiaries_on_the_legal_entity_axis_are_not_added(self):
        d = self._counts(("752,747,825", None, None), ("66,368,056", "dei:LegalEntityAxis", "ppl:PplElectricUtilitiesCorpMember"),
                         ("21,294,223", "dei:LegalEntityAxis", "ppl:LouisvilleGasAndElectricCoMember"))
        assert d.total == 752_747_825.0 and d.by_class == {}

    def test_a_count_repeated_as_a_subsequent_event_is_not_a_second_one(self):
        d = self._counts(("136,149,458", None, None), ("135,907,343", "us-gaap:SubsequentEventTypeAxis", "us-gaap:SubsequentEventMember"))
        assert d.total == 136_149_458.0

    def test_another_axis_beside_the_class_axis_is_still_the_class(self):
        from app.scraper.sec_shares import _classes_from
        d = _classes_from([(30_799_405.0, "2026-10-30", [(self.US, "us-gaap:CommonClassAMember"), ("srt:OwnershipAxis", "ee:ExcelerateEnergyIncMember")]),
                           (82_021_389.0, "2026-10-30", [("srt:OwnershipAxis", "ee:ExcelerateEnergyIncMember"), (self.US, "us-gaap:CommonClassBMember")])])
        assert d.by_class == {"A": 30_799_405.0, "B": 82_021_389.0}

    def test_the_total_stated_beside_its_classes_is_no_class(self):
        d = self._counts(("4,528,133,584", self.US, "us-gaap:CommonClassAMember"), ("1,035,394,860", self.US, "us-gaap:CommonClassBMember"),
                         ("5,563,528,444", self.US, "us-gaap:CommonStockMember"))
        assert d.by_class == {"A": 4_528_133_584.0, "B": 1_035_394_860.0} and d.total == 5_563_528_444.0

    def test_nor_on_the_equity_components_axis_or_without_any(self):
        d = self._counts(("174,316,616", "us-gaap:StatementEquityComponentsAxis", "us-gaap:CommonStockMember"), ("174,316,616", None, None),
                         ("161,015,878", self.US, "us-gaap:CommonClassAMember"), ("13,300,738", self.US, "us-gaap:CommonClassBMember"))
        assert d.by_class == {"A": 161_015_878.0, "B": 13_300_738.0}

    def test_the_total_beside_an_unlettered_class_leaves_the_class(self):
        # Amer Sports: the plain total, "Class ordinary shares" (its Class A) and Class B
        axis = "ifrs-full:ClassesOfOrdinarySharesAxis"
        d = self._counts(("471,376,257", None, None), ("435,143,020", axis, "ambr:ClassOrdinarySharesMember"),
                         ("36,233,237", axis, "ambr:ClassBOrdinarySharesMember"))
        assert d.by_class == {"": 435_143_020.0, "B": 36_233_237.0} and d.total == 471_376_257.0

    # Liberty Media's covers (findings item 350): two tracking stocks until December 2025, one since
    F1, LIVE = "fwona:LibertyFormulaOneGroup", "fwona:LibertyLiveGroup"

    def test_two_tracking_stocks_are_not_added_up(self):
        d = self._counts(
            ("23,990,946", self.US, self.F1 + "CommonClassMember"), ("2,428,597", self.US, self.F1 + "CommonClassBMember"),
            ("223,627,028", self.US, self.F1 + "CommonClassCMember"), ("25,571,676", self.US, self.LIVE + "CommonClassMember"),
            ("2,532,960", self.US, self.LIVE + "CommonClassBMember"), ("63,778,799", self.US, self.LIVE + "CommonClassCMember"))
        from app.scraper.sec_shares import _ordinary_only
        assert d.by_class == {
            "LibertyFormulaOneGroup A": 23_990_946.0, "LibertyFormulaOneGroup B": 2_428_597.0, "LibertyFormulaOneGroup C": 223_627_028.0,
            "LibertyLiveGroup A": 25_571_676.0, "LibertyLiveGroup B": 2_532_960.0, "LibertyLiveGroup C": 63_778_799.0}
        assert d.total == 341_930_006.0 and not _ordinary_only(d)

    def test_one_tracking_stock_is_the_companys_classes(self):
        d = self._counts(("23,991,058", self.US, self.F1 + "CommonClassMember"), ("2,381,188", self.US, self.F1 + "CommonClassBMember"),
                         ("224,336,239", self.US, self.F1 + "CommonClassCMember"))
        assert d.by_class == {"A": 23_991_058.0, "B": 2_381_188.0, "C": 224_336_239.0}

    def test_a_class_without_a_letter_is_class_a_only_beside_the_others(self):
        b = ("10", self.US, "x:CommonClassBMember")
        assert self._counts(("20", self.US, "x:CommonClassMember"), b).by_class == {"A": 20.0, "B": 10.0}
        assert self._counts(("20", self.US, "x:CommonClassMember"), ("5", self.US, "x:CommonClassAMember"), b).by_class == {
            "": 20.0, "A": 5.0, "B": 10.0}
        assert self._counts(("20", self.US, "x:CommonClassMember"), ("7", self.US, "x:GoldenShareMember")).by_class == {
            "": 20.0, "GoldenShare": 7.0}

    def test_each_stock_is_judged_by_its_own_members(self):
        # constructed: one stock's letters say nothing of the other's, and a preferred class of a stock is no share
        d = self._counts(("20", self.US, "x:RedGroupCommonClassMember"), ("8", self.US, "x:BlueGroupCommonClassBMember"),
                         ("9", self.US, "x:BlueGroupCommonClassCMember"), ("5", self.US, "x:ConvertiblePreferredClassAMember"))
        assert d.by_class == {"RedGroup": 20.0, "BlueGroup B": 8.0, "BlueGroup C": 9.0}

    def test_the_parts_of_one_class_are_still_added_up(self):
        # Visa's Class B-1, B-2 and B-3
        d = self._counts(("1,000", self.US, "us-gaap:CommonClassAMember"), ("10", self.US, "v:CommonClassB1Member"),
                         ("20", self.US, "v:CommonClassB2Member"))
        assert d.by_class == {"A": 1000.0, "B": 30.0}

    def test_a_count_of_several_classes_together_is_no_class(self):
        # FinVolution's 20-F for 2025, and the 10-Q of Chicken Soup for the Soul Entertainment of May 2024 (findings item 330)
        a, b = "us-gaap:CommonClassAMember", "us-gaap:CommonClassBMember"
        d = self._counts(("1,216,442,834", self.US, "FINV:CommonClassAAndClassBMember"), ("649,742,834", self.US, a),
                         ("566,700,000", self.US, b), foreign=True)
        assert d.by_class == {"A": 649_742_834.0, "B": 566_700_000.0} and d.total == 1_216_442_834.0
        d = self._counts(("32,458,964", self.US, "csse:CommonClassAndCommonClassBMember"), ("24,804,458", self.US, a), ("7,654,506", self.US, b))
        assert d.by_class == {"A": 24_804_458.0, "B": 7_654_506.0} and d.total == 32_458_964.0

    @pytest.mark.parametrize("member, both", [
        ("x:ClassACommonStockAndClassBCommonStockMember", True), ("x:ClassAAndBOrdinarySharesMember", True),
        ("x:ClassAOrdinarySharesAndADSMember", False),
    ])
    def test_which_members_name_two_classes(self, member, both):
        # constructed: alone such a count is all the shares, beside another it is none
        d = self._counts(("30", self.US, member))
        assert d.total == 30.0 and d.by_class == {}
        d = self._counts(("30", self.US, member), ("10", self.US, "us-gaap:CommonClassBMember"))
        assert (d.total, d.by_class) == ((10.0, {}) if both else (40.0, {"A": 30.0, "B": 10.0}))
        d = self._counts(("30", self.US, member), ("10", self.US, "us-gaap:CommonStockMember"))
        assert (d.total, d.by_class) == ((10.0, {}) if both else (40.0, {"A": 30.0, "": 10.0}))

    def test_an_unlettered_class_that_is_not_the_sum_stays(self):
        # Constellation Brands' Class 1 and TPG's non-voting shares are classes of their own
        d = self._counts(("167,443,419", self.US, "us-gaap:CommonClassAMember"), ("6,605,963", self.US, "us-gaap:NonvotingCommonStockMember"),
                         ("210,848,910", self.US, "us-gaap:CommonClassBMember"))
        assert d.by_class == {"A": 167_443_419.0, "": 6_605_963.0, "B": 210_848_910.0}
        # two classes of the same size: neither is the other's total
        d = self._counts(("1,000", self.US, "us-gaap:CommonStockMember"), ("1,000", self.US, "us-gaap:CommonClassBMember"))
        assert d.by_class == {"": 1_000.0, "B": 1_000.0}
        # a lettered class as large as the others together is a class
        d = self._counts(("2,000", self.US, "us-gaap:CommonClassAMember"), ("1,500", self.US, "us-gaap:NonvotingCommonStockMember"),
                         ("500", self.US, "us-gaap:CommonClassBMember"))
        assert d.by_class == {"A": 2_000.0, "": 1_500.0, "B": 500.0}

    def test_the_total_is_of_the_ordinary_classes_not_of_the_preferred(self):
        d = self._counts(("700", self.US, "us-gaap:CommonClassAMember"), ("300", self.US, "us-gaap:CommonClassBMember"),
                         ("1,000", self.US, "us-gaap:CommonStockMember"), ("50", self.US, "us-gaap:SeriesAPreferredStockMember"),
                         foreign=True)
        assert d.by_class == {"A": 700.0, "B": 300.0, "SeriesAPreferredStock": 50.0}

    def test_a_preferred_class_on_the_equity_axis_is_not_the_common_share(self):
        d = self._counts(("416,270,745", None, None), ("138,756,915", "ifrs-full:ComponentsOfEquityAxis", "mtl:PreferredSharesMember"),
                         foreign=True)
        assert d.by_class == {"": 416_270_745.0, "PreferredShares": 138_756_915.0}

    def test_a_cover_of_co_registrants_alone_has_no_count(self):
        assert self._counts(("200", "dei:LegalEntityAxis", "ctva:EIDPMember")) is None


class TestWhatIsNoShareIsNoClass:
    """Findings item 330: a cover states under the common-stock tag what is no
    share of the issuer's, and added up the company was up to twice its size.
    The members and counts are the real covers': BlackRock's, Restaurant
    Brands', USA Rare Earth's and 1883085's 10-Q of autumn 2026, the 20-F for
    2025 of 1855612, 1899830 and 1598655."""
    US = "us-gaap:StatementClassOfStockAxis"
    _counts = staticmethod(TestOnlyThisIssuersClasses._counts)

    def test_exchangeable_units_and_a_fully_diluted_sum_are_not_shares(self):
        d = self._counts(("154,423,421", None, None), ("7,606,927", self.US, "blk:ExchangeableUnitsMember"),
                         ("162,030,348", self.US, "blk:FullyDilutedSharesMember"))
        assert (d.total, d.by_class) == (154_423_421.0, {})          # never the 324,060,696 of the three
        d = self._counts(("348,350,731", self.US, "us-gaap:CommonClassAMember"),
                         ("102,926,279", self.US, "qsr:PartnershipsExchangeableUnitsMember"))
        assert (d.total, d.by_class) == (348_350_731.0, {})

    def test_warrants_and_the_general_partners_units_are_not_shares_at_a_foreign_filer_either(self):
        d = self._counts(("3,969,290,878", self.US, "us-gaap:CommonClassAMember"), ("128,355,800", self.US, "us-gaap:CommonClassBMember"),
                         ("25,999,981", self.US, "x:WarrantsMember"), foreign=True)
        assert (d.total, d.by_class) == (4_097_646_678.0, {"A": 3_969_290_878.0, "B": 128_355_800.0})
        d = self._counts(("85,059,953", None, None), ("16,788,718", self.US, "us-gaap:CommonClassBMember"),
                         ("20,849,975", self.US, "x:IfrsWarrantMember"), foreign=True)
        assert d.by_class == {"": 85_059_953.0, "B": 16_788_718.0}
        d = self._counts(("16,036,602", None, None), ("1,080,263", self.US, "x:GeneralPartnerUnitsMember"),
                         ("5,084,984", self.US, "x:SeriesPreferenceUnitsMember"), foreign=True)
        assert d.by_class == {"": 16_036_602.0, "SeriesPreferenceUnits": 5_084_984.0}

    def test_a_domestic_filers_preferred_stock_is_not_a_class_of_its_shares(self):
        member = "usar:SeriesACumulativeConvertiblePreferredStockSubjectToPossibleRedemptionMember"
        d = self._counts(("375,319,930", None, None), ("1,224,351", self.US, member))
        assert (d.total, d.by_class) == (375_319_930.0, {})
        d = self._counts(("72,739,104", self.US, "us-gaap:CommonClassAMember"), ("11,288,577", self.US, "us-gaap:CommonClassBMember"),
                         ("2,027,147", self.US, "us-gaap:SeriesAPreferredStockMember"))
        assert (d.total, d.by_class) == (84_027_681.0, {"A": 72_739_104.0, "B": 11_288_577.0})
        d = self._counts(("41,903,015", None, None), ("34,406,683", self.US, "x:SeriesAPreferredUnitMember"))
        assert d.total == 41_903_015.0

    def test_a_foreign_filers_preference_share_stays_a_class(self):
        # Inter & Co: the preference share may be the one that is listed — the name alone does not say
        facts = (("117,037,105", None, None), ("324,284,558", "ifrs-full:ClassesOfShareCapitalAxis", "ifrs-full:PreferenceSharesMember"))
        assert self._counts(*facts, foreign=True).by_class == {"": 117_037_105.0, "PreferenceShares": 324_284_558.0}
        assert self._counts(*facts).by_class == {}

    def test_a_letter_makes_neither_a_class(self):
        # constructed: the kind is read before the letter
        from app.scraper.sec_shares import _class_key
        assert _class_key("ClassAExchangeableUnitsMember") is None and _class_key("ClassBWarrantsMember", foreign=True) is None
        assert _class_key("ClassAPreferredStockMember") is None and _class_key("ClassAPreferredStockMember", foreign=True) == "A"
        # and the words that only look alike are classes as before
        assert _class_key("CommonClassAMember") == "A" and _class_key("SubordinateVotingSharesMember") == "SubordinateVotingShares"

    def test_a_cover_whose_only_other_fact_was_no_share_replaces_the_stale_value(self):
        # USA Rare Earth: the cover tag ended 2025-10-31 at 132,638,561; the cover was refused for its preferred stock
        from app.scraper import sec_client, sec_shares
        html = (_ctx("c", None, "2026-11-06") + _fact("c", "375,319,930")
                + _ctx("p", "usar:SeriesACumulativeConvertiblePreferredStockSubjectToPossibleRedemptionMember", "2026-11-06", self.US)
                + _fact("p", "1,224,351"))
        record = {"filings": {"recent": {"form": ["10-Q"], "filingDate": ["2026-11-12"], "accessionNumber": ["0001-26-000007"],
                                         "primaryDocument": ["q3.htm"]}}}
        dei = {"units": {"shares": [{"end": "2025-10-31", "val": 132_638_561, "form": "10-Q", "accn": "0001-25-000004"}]}}
        with patch.object(sec_client, "_get", side_effect=lambda url: dei if "dei/" in url else {"units": {"shares": []}}), \
             patch.object(sec_client, "_submissions", return_value=record), \
             patch.object(sec_client, "_get_text", return_value=html):
            d = sec_shares.fetch_shares_outstanding_detail("0001970622", on="2026-12-21")
            assert (d.total, d.as_of, d.by_class) == (375_319_930.0, "2026-11-06", {})
            assert sec_shares.unbundled_total(d) == 375_319_930.0            # what a 13F position is divided by
            past = sec_shares.SharesOverTime("0001970622").at("2026-11-16")
            assert (past.total, past.by_class) == (375_319_930.0, {})

    def test_the_cover_of_a_20f_keeps_its_preference_share_for_today_and_for_a_day(self):
        from app.scraper import sec_client, sec_shares
        html = (_ctx("o", None, "2025-12-31") + _fact("o", "117,037,105")
                + _ctx("p", "ifrs-full:PreferenceSharesMember", "2025-12-31") + _fact("p", "324,284,558")
                + _ctx("w", "x:WarrantsMember", "2025-12-31") + _fact("w", "1,000"))
        record = {"filings": {"recent": {"form": ["20-F"], "filingDate": ["2026-03-06"], "accessionNumber": ["0001-26-000002"],
                                         "primaryDocument": ["f.htm"]}}}
        with patch.object(sec_client, "_get", return_value={"units": {"shares": []}}), \
             patch.object(sec_client, "_submissions", return_value=record), \
             patch.object(sec_client, "_get_text", return_value=html), \
             patch.object(sec_shares, "_with_ads_ratios", side_effect=lambda d, *a, **k: d):
            d = sec_shares.fetch_shares_outstanding_detail("0001864163", on="2026-12-21")
            assert d.by_class == {"": 117_037_105.0, "PreferenceShares": 324_284_558.0} and d.underlying
            past = sec_shares.SharesOverTime("0001864163").at("2026-06-30")
            assert past.by_class == {"": 117_037_105.0, "PreferenceShares": 324_284_558.0} and past.underlying


class TestAForeignIssuersCover:
    """A 20-F cover counts the shares themselves (findings item 172). The
    contexts are the ones of the real covers: Vale's 20-F for 2025, Sony's for
    the year to 2026-03-31, Televisa's and Inter & Co's for 2025."""
    VALE = (_ctx("o", "ifrs-full:OrdinarySharesMember", "2025-12-31") + _ctx("g", "vale:GoldenSharesMember", "2025-12-31")
            + _fact("o", "4,268,780,141") + _fact("g", "12"))
    SONY = (_ctx("o", "ifrs-full:OrdinarySharesMember", "2026-03-31") + _ctx("a", "dei:AdrMember", "2026-03-31")
            + _fact("o", "5,907,667,254") + _fact("a", "523,381,332"))
    INTER = (_ctx("c-3", "ifrs-full:OrdinarySharesMember", "2025-12-31") + _ctx("c-4", "ifrs-full:PreferenceSharesMember", "2025-12-31")
             + _fact("c-3", "117,037,105") + _fact("c-4", "324,284,558"))
    TELEVISA = "".join(_ctx(c, f"tv:{m}Member", "2025-12-31") + _fact(c, n) for c, m, n in (
        ("a", "SeriesShares", "110,923,532,639"), ("b", "SeriesBShares", "47,871,844,833"),
        ("l", "SeriesLShares", "76,159,694,921"), ("d", "SeriesDShares", "76,159,694,921")))

    @staticmethod
    def _counts(html):
        from app.scraper.sec_shares import cover_counts, cover_facts
        return cover_counts(cover_facts(html), html, foreign=True)

    def test_the_ordinary_share_is_the_unlettered_class_beside_another(self):
        from app.scraper.sec_insiders import stake_for
        d = self._counts(self.VALE)
        assert d.by_class == {"": 4_268_780_141.0, "GoldenShares": 12.0} and d.total == 4_268_780_153.0
        pick = stake_for({"Common Shares": 410_827.0}, d)
        assert pick["stake_percent"] == 0.0096 and pick["shares_outstanding"] == 4_268_780_141.0
        assert pick["denominator_date"] == "2025-12-31"

    def test_the_receipts_are_a_part_of_the_shares_not_a_second_class(self):
        d = self._counts(self.SONY)
        assert d.total == 5_907_667_254.0 and d.by_class == {}       # never the 6.43bn of both facts added

    def test_only_a_bare_receipt_member_is_left_out(self):
        from app.scraper.sec_shares import _class_key
        assert [_class_key(m) for m in ("AdrMember", "ADSMember", "GdsMember", "AmericanDepositarySharesMember")] == [None] * 4
        # words that merely contain the letters are classes
        assert _class_key("QuadrantSharesMember") == "QuadrantShares" and _class_key("RoadsMember") == "Roads"
        assert _class_key("CommonClassAMember") == "A" and _class_key("NonvotingCommonStockMember") == ""
        assert _class_key(None) == ""

    def test_a_class_the_cover_names_differently_gets_no_percentage(self):
        from app.scraper.sec_insiders import stake_for
        # Inter & Co's cover tags its two classes "ordinary" and "preference"; the Form 4 says "Class A"
        d = self._counts(self.INTER)
        assert d.by_class == {"": 117_037_105.0, "PreferenceShares": 324_284_558.0}
        pick = stake_for({"Class A Common Share": 17_004_716.0}, d)
        assert pick["stake_percent"] is None and pick["shares_outstanding"] is None
        # Televisa: four series, none of them the common share
        t = self._counts(self.TELEVISA)
        assert set(t.by_class) == {"SeriesShares", "SeriesBShares", "SeriesLShares", "SeriesDShares"}
        assert stake_for({"Series A Shares": 1000.0}, t)["shares_outstanding"] is None

    def test_a_bundle_is_never_divided_by_the_shares_of_a_20f_cover(self):
        from dataclasses import replace
        from app.scraper.sec_insiders import stake_for
        d = replace(self._counts(self.SONY), underlying=True)
        assert stake_for({"Common Stock": 661_615.0}, d)["stake_percent"] == 0.0112
        for title in ("American Depositary Shares", "ADSs", "ADR", "Global Depositary Receipts", "CPOs",
                      "Ordinary Participation Certificates", "Certificados de Participacion Ordinarios", "Units"):
            pick = stake_for({title: 661_615.0}, d)
            assert pick["stake_percent"] is None and pick["shares_outstanding"] is None, title
        # a 10-Q issuer's own count divides whatever its filers call the security, as before
        home = replace(d, underlying=False)
        assert stake_for({"Units": 661_615.0}, home)["stake_percent"] == 0.0112

    def _cover(self, form, html, on="2026-11-29", newest=False):
        from app.scraper import sec_client, sec_shares
        subs = {"filings": {"recent": {"form": ["6-K", form], "accessionNumber": ["0-1", "0-2"],
                                        "primaryDocument": ["a.htm", "b.htm"]}}}
        with patch.object(sec_client, "_submissions", return_value=subs), \
             patch.object(sec_client, "_get_text", return_value=html):
            return sec_shares.newest_cover("0000917851") if newest else sec_shares._shares_outstanding_from_cover("0000917851", on)

    def test_a_20f_cover_is_read_and_marked(self):
        from app.scraper import sec_shares
        d = self._cover("20-F", self.VALE)
        assert d.underlying and d.by_class[""] == 4_268_780_141.0
        assert not self._cover("10-K", self.VALE).underlying
        # it never reaches the 13F path, whose filers hold receipts
        assert sec_shares.unbundled_total(d) is None
        assert sec_shares.unbundled_total(self._cover("10-K", self.VALE)) == 4_268_780_153.0
        assert sec_shares.unbundled_total(None) is None
        # the mark survives the scrape result's dict
        from dataclasses import asdict
        assert sec_shares._as_detail(asdict(d)) == d
        assert sec_shares._as_detail({"total": 5.0, "as_of": None, "by_class": {}}).underlying is False

    TWO_CLASSES = (_ctx("a", "us-gaap:CommonClassAMember", "2025-12-31") + _ctx("b", "us-gaap:CommonClassBMember", "2025-12-31")
                   + _fact("a", "1,025,164,562") + _fact("b", "204,338,749"))

    def test_classes_that_share_unequally_are_marked_on_a_foreign_cover(self):
        # Wise's two nominal values stand on its 20-F's cover itself (findings item 330)
        from app.scraper import sec_shares
        wise = self.TWO_CLASSES + ("<p>Class A ordinary shares, nominal value $0.01 per share, and 204,338,749 "
                                   "Class B ordinary shares, nominal value $0.000000001 per share, were outstanding</p>")
        d = self._cover("20-F", wise)
        assert d.unequal and d.underlying and d.foreign and set(d.by_class) == {"A", "B"}
        assert not self._cover("20-F", self.TWO_CLASSES).unequal
        assert not self._cover("20-F", self.VALE.replace("GoldenSharesMember", "AdrMember") + wise[len(self.TWO_CLASSES):]).unequal
        assert not self._cover("10-K", wise).unequal                   # a US company's par value says nothing
        from dataclasses import asdict
        assert sec_shares._as_detail(asdict(d)) == d

    @pytest.mark.parametrize("text, unequal", [
        # the words of Berkshire Hathaway's and Biglari Holdings' reports of November 2026
        ("* Net earnings per average equivalent Class B share outstanding is equal to one-fifteen-hundredth of the "
         "equivalent Class A amount.&nbsp;See Note 18.", True),
        ("*Net earnings (loss) per average equivalent Class&#160;B share\n outstanding are <i>one-fifth</i> of the equivalent Class A share or "
         "$ 0.78 and $ 20.63 for the third quarter", True),
        ("Each Class B common share possesses voting rights equal to one-ten-thousandth (1/10,000) of the voting rights of a Class A share", False),
        ("Net earnings per average equivalent Class B share outstanding is equal to the Class A amount", False),
        ("Class B units are economically equivalent to shares of Class A common stock on a one-for-one basis", False),
        ("dividends equal to 35 times the value of those of a common share", False)])
    def test_a_us_company_says_so_beside_its_earnings_per_share(self, text, unequal):
        assert self._cover("10-Q", f"{self.TWO_CLASSES}<p>{text}</p>").unequal is unequal

    def test_its_receipts_are_not_asked_for(self):
        from app.scraper import sec_shares
        with patch.object(sec_shares, "_with_ads_ratios", side_effect=AssertionError("a request for nothing")):
            assert self._cover("10-Q", self.TWO_CLASSES).by_class == {"A": 1_025_164_562.0, "B": 204_338_749.0}

    def test_one_class_alone_is_no_part_of_another(self):
        one = _ctx("a", "us-gaap:CommonClassAMember", "2025-12-31") + _fact("a", "1,025,164,562")
        assert not self._cover("10-Q", one + "<p>equivalent Class B share outstanding is equal to one-fifth of the equivalent Class A amount</p>").unequal

    @pytest.mark.parametrize("text, unequal", [
        # the words of the 20-Fs for 2025: Sunrise, Wise, Grifols, Nebius, Lilium
        ("“Sunrise Class A Common Shares” Class A common shares of Sunrise, par value CHF 0.10 per share “Sunrise Class B Shares” "
         "Class B shares with privileged voting rights of Sunrise, par value CHF 0.01 per share", True),
        ("Class A ordinary shares, nominal value $0.01 per share, and 204,338,749 Class B ordinary shares, nominal value "
         "$0.000000001 per share, were issued", True),
        ("● Class A shares: 426,129,798 ordinary shares with a par value of €0.25 each. ● Class B shares: 261,425,110 non-voting "
         "preference shares with a par value of €0.05 each.", True),
        ("each Class A share with a par value of €0.01 carries the right to cast one vote, each Class B share with a par value "
         "of €0.10 carries the right to cast ten votes", True),
        # Gol's preferred share gets 35 times a common one's dividend, Azul's 75 times
        ("our preferred shares are non-voting and have the right to receive dividends per share equal to 35 times the value of "
         "the dividends received per common share", True),
        ("dividends equal to seventy-five ( 75 ) times the amount paid for each common share", True),
        # Cheetah Mobile, and Sunrise's Class A alone, whose value stands there in two spellings
        ("Class A ordinary shares, par value US$0.000025 per share and 1,040,686,985 Class B ordinary shares, par value "
         "US$0.000025 per share", False),
        ("Class A common shares, nominal value CHF 0.1 per share; Class A common shares, par value CHF 0.10 per share", False),
        # one value in common is enough: the other is of before a split
        ("Class A ordinary shares, par value $0.0001; Class B ordinary shares, par value $0.0001; until 2021 Class B ordinary "
         "shares of a par value of $0.001", False),
        # Lilium: a value behind two classes' names is the second one's
        ("Class A ordinary shares, nominal value €0.01; each converted into one Class A share and one Class C ordinary share, "
         "nominal value € 0.02", True),
        # FinVolution: far from any dividend
        ("our ability to pay dividends is limited. If the employer still fails to rectify the failure to make social insurance "
         "contributions within the stipulated deadline, it may be subject to a fine ranging from one to three times the amount "
         "overdue", False),
        ("The dividends were paid at times. The value of a share", False),
        ("", False),
    ])
    def test_two_classes_without_a_nominal_value_in_common(self, text, unequal):
        from app.scraper.sec_shares import classes_share_unequally
        assert classes_share_unequally(f"<body><p>{text}</p></body>") is unequal

    @pytest.mark.parametrize("forms, foreign", [
        (["6-K", "20-F"], True), (["6-K", "20-F", "10-K"], True), (["8-K", "10-Q", "20-F"], False),
        (["20-F/A", "6-K"], False), (["40-F"], False), ([], False),
    ])
    def test_who_reports_as_a_foreign_company(self, forms, foreign):
        # Wise and Bladex state no country on EDGAR; the newest report tells
        from app.scraper import sec_client, sec_shares
        with patch.object(sec_client, "_submissions", return_value={"filings": {"recent": {"form": forms}}}):
            assert sec_shares.files_20f("0002099039") is foreign
        with patch.object(sec_client, "_submissions", return_value={}):
            assert sec_shares.files_20f("0002099039") is False

    @pytest.mark.parametrize("status, raised", [(404, False), (503, True)])
    def test_a_number_nobody_files_under_has_no_reports(self, status, raised):
        import httpx
        from app.scraper import sec_client, sec_shares
        answer = httpx.HTTPStatusError("", request=httpx.Request("GET", "https://example.test/"), response=httpx.Response(status))
        with patch.object(sec_client, "_submissions", side_effect=answer):
            if raised:
                with pytest.raises(httpx.HTTPStatusError):
                    sec_shares.files_20f("0002043143")
            else:
                assert sec_shares.files_20f("0002043143") is False

    def test_a_20f_cover_that_stopped_is_not_the_current_count(self):
        assert self._cover("20-F", self.VALE, on="2027-06-01") is None     # counted 2025-12-31: 17 months
        assert self._cover("20-F", self.VALE, on="2027-03-01") is not None
        assert self._cover("10-K", self.VALE, on="2027-06-01") is not None  # a 10-K cover as before
        assert self._cover("40-F", self.VALE) is None                       # not a cover this reads

    def test_the_newest_cover_is_read_however_old(self):
        last = self._cover("20-F", self.VALE.replace("2025-12-31", "2011-12-31"), newest=True)
        assert last.as_of == "2011-12-31" and last.foreign and last.underlying and last.by_class[""] == 4_268_780_141.0
        home = self._cover("10-K", self.VALE, newest=True)
        assert not (home.foreign or home.underlying) and home.total == 4_268_780_153.0
        assert self._cover("40-F", self.VALE, newest=True) is None and self._cover("20-F", "<html></html>", newest=True) is None

    def test_the_13f_total_refuses_a_20f_cover(self):
        from app.scraper import sec_client, sec_shares
        cover = sec_shares.SharesOutstanding(5_907_667_254.0, "2026-03-31", {}, underlying=True)
        with patch.object(sec_client, "_get", return_value={"units": {}}), \
             patch.object(sec_shares, "_shares_outstanding_from_cover", return_value=cover):
            d = sec_shares.fetch_shares_outstanding_detail("0000313838")
        assert d == cover and sec_shares.unbundled_total(d) is None

    def test_the_cover_is_asked_about_the_day_the_stake_is_computed_for(self):
        from app.scraper import sec_client, sec_shares
        with patch.object(sec_client, "_get", return_value={"units": {}}), \
             patch.object(sec_shares, "_shares_outstanding_from_cover", return_value=None) as fromcover:
            sec_shares.fetch_shares_outstanding_detail("0000313838", on="2027-06-01")
        assert fromcover.call_args.args == ("0000313838", "2027-06-01", None)


class TestDepositaryShares:
    """Findings item 173: a 20-F filer's count is of shares, and a holding
    stated in depositary shares is measured through the ratio the issuer
    states — the one in force on the holding's day."""
    #: the concept API serves Embraer's 20-F count like a 10-K's, with its form
    EMBRAER = {"units": {"shares": [{"end": "2024-12-31", "val": 734_000_000, "form": "20-F"},
                                    {"end": "2025-12-31", "val": 722_766_139, "form": "20-F"}]}}
    COVER = ("<body><p>Common shares, without par value (represented by, and traded only in the form of, American "
             "Depositary Shares, with each American Depositary Share representing four common shares)</p></body>")

    def _detail(self, facts=None, report=("20-F", "2026-03-30", COVER), f6=None, **kw):
        from app.scraper import sec_client, sec_shares
        with patch.object(sec_client, "_get", return_value=facts or self.EMBRAER), \
             patch.object(sec_shares, "_newest_report", return_value=report) as newest:
            d = sec_shares.fetch_shares_outstanding_detail("0001355444", on="2026-11-30", f6=f6 or {}, **kw)
        return d, newest

    def _f6(self, ratio, day):
        from app.scraper.sec_ads import AdsStatement
        return {"ratio": AdsStatement(float(ratio), "", False), "ratio_date": day}

    def test_a_20f_count_from_the_concept_api_is_marked_and_carries_the_ratio(self):
        d, newest = self._detail()
        assert d.foreign and not d.underlying and d.total == 722_766_139.0
        assert d.ads_ratios == (("2026-03-30", 4.0, ""),)
        assert newest.call_args.args == ("0001355444", ("20-F",))

    def test_a_domestic_filers_count_is_as_it_was(self):
        from app.scraper import sec_shares
        home = {"units": {"shares": [{"end": "2026-09-30", "val": 15_000_000_000, "form": "10-Q"}]}}
        d, newest = self._detail(home)
        assert d == sec_shares.SharesOutstanding(15_000_000_000.0, "2026-09-30", {}) and not newest.called

    def test_the_13f_total_of_a_concept_count_is_unchanged(self):
        # the cover path's refusal (item 172) is not widened here: a 20-F filer
        # may list the share itself, and that needs the position's CUSIP
        from app.scraper import sec_shares
        d, _ = self._detail()
        assert sec_shares.unbundled_total(d) == 722_766_139.0

    def test_an_f6_filed_after_the_report_is_the_newer_word(self):
        d, _ = self._detail(f6=self._f6(1, "2026-10-30"))
        assert d.ads_ratios == (("2026-03-30", 4.0, ""), ("2026-10-30", 1.0, ""))
        assert d.ads_ratio("2026-03-20") == (4.0, "")         # before both: the older statement held then too
        assert d.ads_ratio("2026-08-01") == (4.0, "")
        assert d.ads_ratio("2026-10-30") == (1.0, "")
        assert d.ads_ratio("2026-11-18T00:00:00") == (1.0, "")
        assert d.ads_ratio() == (1.0, "")                     # no day: the ratio now

    def test_an_f6_older_than_the_report_is_left_out(self):
        # Baidu: its newest F-6 that says is of 2005 (one share); the 20-F of 2026 says eight
        d, _ = self._detail(f6=self._f6(1, "2005-07-12"))
        assert d.ads_ratios == (("2026-03-30", 4.0, ""),)

    def test_the_f6_alone_when_the_report_states_none(self):
        d, _ = self._detail(report=("20-F", "2026-03-30", "<body>Common Shares</body>"), f6=self._f6(2, "2016-07-20"))
        assert d.ads_ratios == (("2016-07-20", 2.0, ""),)

    def test_no_statement_no_ratio(self):
        d, _ = self._detail(report=None)
        assert d.foreign and d.ads_ratios == () and d.ads_ratio("2026-11-01") is None

    def test_the_f6_is_read_when_the_caller_has_none(self):
        from app.scraper import sec_client, sec_f6, sec_shares
        with patch.object(sec_client, "_get", return_value=self.EMBRAER), \
             patch.object(sec_shares, "_newest_report", return_value=None), \
             patch.object(sec_f6, "fetch_ads_cusips", return_value=self._f6(1, "2026-10-30")) as read:
            d = sec_shares.fetch_shares_outstanding_detail("0001355444", on="2026-11-30")
        assert read.call_args.args == ("0001355444",) and d.ads_ratios == (("2026-10-30", 1.0, ""),)

    def test_a_20f_cover_count_carries_the_ratio_of_the_same_document(self):
        from app.scraper import sec_client, sec_shares
        html = TestAForeignIssuersCover.VALE + ("<p>American Depositary Shares (evidenced by American Depositary "
                                                "Receipts), each representing one common share of Vale</p>")
        subs = {"filings": {"recent": {"form": ["6-K", "20-F"], "accessionNumber": ["0-1", "0-2"],
                                        "primaryDocument": ["a.htm", "b.htm"], "filingDate": ["2026-05-01", "2026-03-27"]}}}
        with patch.object(sec_client, "_submissions", return_value=subs), \
             patch.object(sec_client, "_get_text", return_value=html) as get:
            d = sec_shares._shares_outstanding_from_cover("0000917851", "2026-11-29", {})
        assert d.underlying and d.foreign and d.ads_ratios == (("2026-03-27", 1.0, ""),)
        assert get.call_count == 1, "the report is read once"

    def test_the_statements_survive_the_scrape_results_dict(self):
        import json
        from dataclasses import asdict
        from app.scraper import sec_shares
        d, _ = self._detail(f6=self._f6(1, "2026-10-30"))
        assert sec_shares._as_detail(json.loads(json.dumps(asdict(d)))) == d

    # ── the stake ────────────────────────────────────────────────────────────

    def test_depositary_shares_are_measured_through_the_ratio_of_their_day(self):
        from app.scraper.sec_insiders import stake_for
        d, _ = self._detail(f6=self._f6(1, "2026-10-30"))
        march = stake_for({"American Depositary Shares": 250.0}, d, on="2026-03-20")
        assert (march["shares_outstanding"], march["stake_percent"]) == (722_766_139.0 / 4, 0.0001)
        assert march["denominator_date"] == "2025-12-31"
        november = stake_for({"American Depositary Shares": 250.0}, d, on="2026-11-15")
        assert november["shares_outstanding"] == 722_766_139.0
        assert stake_for({"American Depositary Shares": 250.0}, d)["shares_outstanding"] == 722_766_139.0
        # the share itself is measured as before
        assert stake_for({"Common Shares": 600.0}, d, on="2026-04-27")["shares_outstanding"] == 722_766_139.0

    @pytest.mark.parametrize("title", ["American Depositary Shares (TSM)", "American Depository Receipts", "ADSs", "ADR", "GDRs"])
    def test_every_way_a_receipt_is_titled(self, title):
        from app.scraper.sec_insiders import stake_for
        d, _ = self._detail()
        assert stake_for({title: 9_445.0}, d)["shares_outstanding"] == 722_766_139.0 / 4

    @pytest.mark.parametrize("title", ["CPOs", "Units", "Preferred American Depositary Shares",
                                       "ADSs representing Ordinary Participation Certificates"])
    def test_another_bundle_stays_a_count(self, title):
        from app.scraper.sec_insiders import stake_for
        d, _ = self._detail()
        pick = stake_for({title: 9_445.0}, d)
        assert (pick["shares_owned"], pick["stake_percent"], pick["shares_outstanding"]) == (9_445.0, None, None)

    def test_without_a_stated_ratio_a_receipt_stays_a_count(self):
        from app.scraper.sec_insiders import stake_for
        d, _ = self._detail(report=None)
        pick = stake_for({"American Depositary Shares": 250.0}, d)
        assert (pick["stake_percent"], pick["shares_outstanding"]) == (None, None)
        assert stake_for({"Common Shares": 600.0}, d)["shares_outstanding"] == 722_766_139.0

    # ── the preferred share (findings item 180) ──────────────────────────────

    @pytest.mark.parametrize("title", ["Preferred Shares", "Series A Preferred Stock", "6.5% Pfd Stock",
                                       "Class B Preferred Stock"])
    def test_a_preferred_holding_is_not_divided_by_the_common_shares(self, title):
        from app.scraper import sec_shares
        from app.scraper.sec_insiders import stake_for
        for detail in (sec_shares.SharesOutstanding(7_442_231_382.0, "2026-09-30", {}),
                       sec_shares.SharesOutstanding(7_442_231_382.0, "2026-09-30", {"": 7_442_231_382.0}),
                       sec_shares.SharesOutstanding(1_000.0, "2026-09-30", {"A": 600.0, "B": 400.0})):
            pick = stake_for({title: 3_250.0}, detail)
            assert (pick["shares_owned"], pick["stake_percent"], pick["shares_outstanding"],
                    pick["denominator_date"]) == (3_250.0, None, None, None)

    @pytest.mark.parametrize("title", ["Common Stock", "Common Stock issuable on conversion of Preferred Stock",
                                       "Ordinary Shares (formerly Preferred)"])
    def test_a_title_that_names_the_common_share_is_divided(self, title):
        from app.scraper import sec_shares
        from app.scraper.sec_insiders import stake_for
        home = sec_shares.SharesOutstanding(1_000_000.0, "2026-09-30", {})
        assert stake_for({title: 10_000.0}, home)["stake_percent"] == 1.0

    def test_the_common_holding_is_the_pick_beside_a_larger_preferred_one(self):
        # divided by the common count, 500,000 preferred shares read as 50 % and won the edge
        from app.scraper import sec_shares
        from app.scraper.sec_insiders import stake_for
        home = sec_shares.SharesOutstanding(1_000_000.0, "2026-09-30", {})
        pick = stake_for({"Series A Preferred Stock": 500_000.0, "Common Stock": 1_000.0}, home)
        assert (pick["share_class"], pick["stake_percent"]) == ("Common Stock", 0.1)

    def test_a_domestic_issuers_receipt_title_is_divided_as_before(self):
        from app.scraper import sec_shares
        from app.scraper.sec_insiders import stake_for
        home = sec_shares.SharesOutstanding(1_000_000.0, "2026-09-30", {})
        assert stake_for({"Depositary Shares": 10_000.0}, home)["stake_percent"] == 1.0

    def test_the_deposited_class_is_the_one_counted(self):
        from app.scraper import sec_shares
        from app.scraper.sec_insiders import stake_for
        # Baidu: 1 ADS = 8 Class A shares, the cover counts A and B
        baidu = sec_shares.SharesOutstanding(2_800.0, "2025-12-31", {"A": 2_240.0, "B": 560.0}, underlying=True,
                                             foreign=True, ads_ratios=(("2026-03-17", 8.0, "A"),))
        assert stake_for({"American Depositary Shares": 28.0}, baidu)["shares_outstanding"] == 280.0
        # Vale: the common share beside the golden shares
        vale = sec_shares.SharesOutstanding(112.0, "2025-12-31", {"": 100.0, "GoldenShares": 12.0}, underlying=True,
                                            foreign=True, ads_ratios=(("2026-03-27", 1.0, ""),))
        assert stake_for({"ADSs": 5.0}, vale)["shares_outstanding"] == 100.0
        # a class the cover does not count: no denominator
        other = sec_shares.SharesOutstanding(112.0, "2025-12-31", {"A": 100.0, "B": 12.0}, underlying=True,
                                             foreign=True, ads_ratios=(("2026-03-27", 1.0, ""),))
        assert stake_for({"ADSs": 5.0}, other)["shares_outstanding"] is None


class Test13FPositions:
    """findings item 179: TSMC's 13F holders of ADSs stood over its count of
    shares — five to an ADS — because only a 20-F COVER's count was refused."""

    TSMC = dict(total=25_932_524_521.0, as_of="2025-12-31", by_class={})

    def _detail(self, ratios=(("2026-04-16", 5.0, ""),), **kw):
        from app.scraper import sec_shares
        return sec_shares.SharesOutstanding(**{**self.TSMC, "foreign": True, "ads_ratios": tuple(ratios), **kw})

    def _pos(self, receipt, title="SPONSORED ADS", period="2026-09-30"):
        return {"shares": 1_000_000, "share_class": title, "period": period, "receipt": receipt}

    def test_a_receipt_position_is_divided_by_the_receipts(self):
        from app.scraper import sec_shares
        assert sec_shares.total_for_13f(self._detail(), self._pos(True)) == 25_932_524_521.0 / 5

    def test_a_position_in_the_share_itself_keeps_the_total(self):
        from app.scraper import sec_shares
        assert sec_shares.total_for_13f(self._detail(), self._pos(False, "COM")) == 25_932_524_521.0

    def test_the_ratio_is_the_one_of_the_positions_quarter(self):
        from app.scraper import sec_shares
        d = self._detail(ratios=(("2026-03-30", 4.0, ""), ("2026-10-30", 1.0, "")))
        assert sec_shares.total_for_13f(d, self._pos(True, period="2026-06-30")) == 25_932_524_521.0 / 4
        assert sec_shares.total_for_13f(d, self._pos(True, period="2026-12-31")) == 25_932_524_521.0

    def test_without_a_stated_ratio_a_receipt_has_no_denominator(self):
        from app.scraper import sec_shares
        assert sec_shares.total_for_13f(self._detail(ratios=()), self._pos(True)) is None
        # the share itself is measured: Spotify lists its shares, no receipt
        assert sec_shares.total_for_13f(self._detail(ratios=()), self._pos(False, "SHS")) == 25_932_524_521.0

    @pytest.mark.parametrize("title", ["SPON ADR PFD", "SP ADR REP PREF", "ADR Preferred"])
    def test_a_receipt_on_the_preferred_share_has_none(self, title):
        from app.scraper import sec_shares
        assert sec_shares.total_for_13f(self._detail(), self._pos(True, title)) is None

    def test_a_covers_count_divides_receipts_and_what_is_known_to_be_the_share(self):
        """Televisa's filers hold a bundle of 585 shares, and a title does not tell; VTEX's hold its class A, by its number."""
        from app.scraper import sec_shares
        cover = self._detail(underlying=True)
        assert sec_shares.total_for_13f(cover, self._pos(True)) == 25_932_524_521.0 / 5
        assert sec_shares.total_for_13f(cover, self._pos(False, "COM")) is None
        assert sec_shares.total_for_13f(cover, {**self._pos(False, "COM"), "foreign_share": True}) == 25_932_524_521.0

    def test_the_receipts_are_those_all_classes_would_make(self):
        """As at home: a position is a part of the whole company, not of the class it is in."""
        from app.scraper import sec_shares
        d = self._detail(ratios=(("2026-04-16", 20.0, "B"),), by_class={"B": 60_000.0, "A": 400.0}, total=60_400.0)
        assert sec_shares.total_for_13f(d, self._pos(True)) == 3_020.0

    def test_a_domestic_issuer_is_divided_as_before(self):
        from app.scraper import sec_shares
        home = sec_shares.SharesOutstanding(1_000_000.0, "2026-09-30", {})
        assert sec_shares.total_for_13f(home, self._pos(True, "DEP SHS")) == 1_000_000.0
        assert sec_shares.total_for_13f(home, self._pos(False, "COM")) == 1_000_000.0
        assert sec_shares.total_for_13f(None, self._pos(True)) is None



class TestTheCountAsOfADay:
    """Findings item 254: the count a 13D/G statement is measured against is
    the issuer's as of the statement's time — the age limit runs from the day
    asked for, never from today."""
    # Verastem's cover counts, 10-Q by 10-Q
    SERIES = {"units": {"shares": [{"end": "2022-01-31", "val": 12_000_000, "form": "10-K"},
                                   {"end": "2026-08-03", "val": 90_563_441, "form": "10-Q"},
                                   {"end": "2026-11-02", "val": 126_014_804, "form": "10-Q"}]}}

    def _over_time(self, facts=None):
        from app.scraper import sec_client, sec_shares
        got = patch.object(sec_client, "_get", return_value=facts if facts is not None else self.SERIES)
        return sec_shares.SharesOverTime("0001526119"), got

    def test_the_newest_count_on_or_before_the_day(self):
        from app.scraper.sec_shares import SharesOutstanding
        counts, got = self._over_time()
        with got:
            assert counts.at("2026-11-16") == SharesOutstanding(126_014_804.0, "2026-11-02", {})
            assert counts.at("2026-11-02").total == 126_014_804.0
            assert counts.at("2026-11-01").total == 90_563_441.0           # what it reported later is not taken
            assert counts.at("2026-11-01T09:30:00").total == 90_563_441.0

    def test_the_age_limit_runs_from_the_day_asked_for(self):
        counts, got = self._over_time()
        with got, patch("app.scraper.sec_shares._newest_report", return_value=None):
            assert counts.at("2022-02-14").total == 12_000_000.0           # four years ago: the count of then
            assert counts.at("2023-04-25").total == 12_000_000.0           # fifteen months on, to the day
            assert counts.at("2023-04-27") is None                         # … and no longer
            assert counts.at("2021-12-31") is None                         # before the first count
            assert counts.at("") is None and counts.at(None) is None

    def test_the_first_count_from_a_day(self):
        # findings item 309: the other side of a merger's closing from `at`
        from app.scraper.sec_shares import SharesOutstanding
        counts, got = self._over_time()
        with got as get:
            assert counts.first_from("2026-08-04") == SharesOutstanding(126_014_804.0, "2026-11-02", {})
            assert counts.first_from("2026-08-03").total == 90_563_441.0       # the day itself counts
            assert counts.first_from("2026-04-16").total == 90_563_441.0       # the first, not the newest
            assert counts.first_from("2026-01-14") is None                     # more than 200 days on: another event's
            assert counts.first_from("2026-01-15").total == 90_563_441.0       # 200 days, to the day
            assert counts.first_from("2026-11-03") is None                     # none reported since
            assert counts.first_from("") is None and counts.first_from(None) is None and counts.first_from("soon") is None
            counts.at("2026-11-16")
        assert get.call_count == 2                                             # each series once, shared with `at`

    def test_the_first_count_from_a_day_in_the_second_series_and_of_a_20f_filer(self):
        from app.scraper import sec_client, sec_shares
        by_url = {"dei/EntityCommonStockSharesOutstanding": {"units": {"shares": [{"end": "2020-01-31", "val": 5}]}},
                  "us-gaap/CommonStockSharesOutstanding": {"units": {"shares": [{"end": "2026-09-30", "val": 94_469_000, "form": "20-F"}]}}}
        with patch.object(sec_client, "_get", side_effect=lambda url: next(v for k, v in by_url.items() if k in url)):
            got = sec_shares.SharesOverTime("0001526119").first_from("2026-08-01")
        assert got.total == 94_469_000.0 and got.foreign

    def test_the_series_is_read_once_for_every_day(self):
        counts, got = self._over_time()
        with got as get:
            for day in ("2026-11-16", "2026-09-30", "2026-08-13", "2026-11-16"):
                counts.at(day)
        assert get.call_count == 1

    def test_the_second_series_where_the_first_has_no_count_of_the_time(self):
        from app.scraper import sec_client, sec_shares
        by_url = {"dei/EntityCommonStockSharesOutstanding": {"units": {"shares": [{"end": "2020-01-31", "val": 5}]}},
                  "us-gaap/CommonStockSharesOutstanding": {"units": {"shares": [{"end": "2026-09-30", "val": 94_469_000}]}}}
        with patch.object(sec_client, "_get", side_effect=lambda url: next(v for k, v in by_url.items() if k in url)):
            assert sec_shares.SharesOverTime("0001526119").at("2026-11-16").total == 94_469_000.0

    def test_a_20f_filers_count_is_marked(self):
        counts, got = self._over_time({"units": {"shares": [{"end": "2025-12-31", "val": 722_766_139, "form": "20-F"}]}})
        with got:
            d = counts.at("2026-06-30")
        assert d.foreign and not d.underlying and d.ads_ratios == ()

    COVER = ('<ix:nonFraction name="dei:EntityCommonStockSharesOutstanding" contextRef="a">118,117,620</ix:nonFraction>'
             '<ix:nonFraction name="dei:EntityCommonStockSharesOutstanding" contextRef="b">9,213,489</ix:nonFraction>'
             '<xbrli:context id="a"><xbrli:entity><xbrli:segment><xbrldi:explicitMember '
             'dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassAMember</xbrldi:explicitMember>'
             '</xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-10-30</xbrli:instant></xbrli:period></xbrli:context>'
             '<xbrli:context id="b"><xbrli:entity><xbrli:segment><xbrldi:explicitMember '
             'dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassBMember</xbrldi:explicitMember>'
             '</xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-10-30</xbrli:instant></xbrli:period></xbrli:context>')
    RECORD = {"filings": {"recent": {"form": ["8-K", "10-Q", "SCHEDULE 13G", "10-Q", "10-K"],
                                     "filingDate": ["2026-11-20", "2026-11-05", "2026-08-14", "2026-08-06", "2026-02-27"],
                                     "accessionNumber": ["0001-26-000005", "0001-26-000004", "0001-26-000003",
                                                         "0001-26-000002", "0001-26-000001"],
                                     "primaryDocument": ["k.htm", "q3.htm", "g.xml", "q2.htm", "k10.htm"]}}}

    def _cover(self, days, record=None, docs=None):
        from app.scraper import sec_client, sec_shares
        read = []

        def text(url):
            read.append(url.rsplit("/", 1)[1])
            return (docs or {}).get(read[-1], self.COVER)
        counts = sec_shares.SharesOverTime("0001920406")
        with patch.object(sec_client, "_get", return_value={"units": {}}), \
             patch.object(sec_client, "_submissions", return_value=record or self.RECORD), \
             patch.object(sec_client, "_get_text", side_effect=text):
            return [counts.at(d) for d in days], read

    def test_a_company_with_classes_is_read_from_the_cover_filed_last_before_the_day(self):
        (d,), read = self._cover(["2026-11-16"])
        assert read == ["q3.htm"]
        assert d.by_class == {"A": 118_117_620.0, "B": 9_213_489.0} and d.as_of == "2026-10-30"

    def test_the_classes_of_a_day_are_on_the_cover_whatever_the_series_says(self):
        # findings item 394: the plain-tag series answers `at`, and names no class
        from app.scraper import sec_client, sec_shares
        counts = sec_shares.SharesOverTime("0001920406")
        with patch.object(sec_client, "_get", return_value=self.SERIES) as series, \
             patch.object(sec_client, "_submissions", return_value=self.RECORD), \
             patch.object(sec_client, "_get_text", return_value=self.COVER):
            assert counts.at("2026-11-16").by_class == {}
            asked = series.call_count
            assert counts.classes_at("2026-11-16").by_class == {"A": 118_117_620.0, "B": 9_213_489.0}
            assert counts.classes_at("2026-10-29") is None                     # the cover counts a later day's
        assert series.call_count == asked

    def test_a_report_filed_after_the_day_is_not_read(self):
        old = self.COVER.replace("2026-10-30", "2026-07-31")
        (d, same), read = self._cover(["2026-11-04", "2026-08-06"], docs={"q2.htm": old})
        assert read == ["q2.htm"]                                           # one report answers both days, read once
        assert d.as_of == same.as_of == "2026-07-31"

    def test_a_cover_older_than_the_limit_is_no_count_of_the_day(self):
        (d,), _ = self._cover(["2028-06-01"])
        assert d is None
        (d,), _ = self._cover(["2026-01-15"])                               # before its first report
        assert d is None
        (d,), _ = self._cover(["2026-11-16"], docs={"q3.htm": re.sub(r"<xbrli:instant>.*?</xbrli:instant>", "", self.COVER)})
        assert d is None                                                    # a count nobody dated

    def test_a_20f_cover_counts_the_shares_themselves(self):
        record = {"filings": {"recent": {"form": ["20-F"], "filingDate": ["2026-11-05"],
                                         "accessionNumber": ["0001-26-000004"], "primaryDocument": ["f.htm"]}}}
        (d,), _ = self._cover(["2026-11-16"], record=record)
        assert d.foreign and d.underlying

    def test_the_newest_report_of_all_is_still_the_one_read_for_today(self):
        from app.scraper import sec_client, sec_shares
        with patch.object(sec_client, "_submissions", return_value=self.RECORD), \
             patch.object(sec_client, "_get_text", return_value="doc") as text:
            assert sec_shares._newest_report("0001920406", ("10-Q", "10-K"))[:2] == ("10-Q", "2026-11-05")
            assert sec_shares._newest_report("0001920406", ("10-Q", "10-K"), before="2026-11-04")[:2] == ("10-Q", "2026-08-06")
            assert sec_shares._newest_report("0001920406", ("10-Q", "10-K"), before="2026-02-26") is None
        assert text.call_count == 2


class TestAStoppedSeriesYieldsToTheNewerCover:
    """Findings item 329: a plain tag's value can be young enough and still
    not the count — HMH Holding's balance sheet of March 2026 counted the
    1,000 shares of the shell before its IPO, the 10-Q of November counts
    12,201,501 Class A and 31,891,652 Class B shares on its cover."""
    RECORD = {"filings": {"recent": {"form": ["8-K", "10-Q", "10-Q"], "filingDate": ["2026-11-10", "2026-11-04", "2026-05-06"],
                                     "accessionNumber": ["0001-26-000009", "0001-26-000007", "0001-26-000003"],
                                     "primaryDocument": ["k.htm", "q3.htm", "q1.htm"]}}}
    SHELL = [{"end": "2025-12-31", "val": 1000, "form": "10-Q", "accn": "0001-26-000003"},
             {"end": "2026-03-31", "val": 1000, "form": "10-Q", "accn": "0001-26-000003"}]
    LIVE = SHELL + [{"end": "2026-09-30", "val": 44_000_000, "form": "10-Q", "accn": "0001-26-000007"}]

    @staticmethod
    def _cover(as_of="2026-10-31"):
        from app.scraper.sec_shares import SharesOutstanding
        return SharesOutstanding(44_093_153.0, as_of, {"A": 12_201_501.0, "B": 31_891_652.0})

    def _detail(self, dei=(), usgaap=(), cover=None, on="2026-12-21"):
        from app.scraper import sec_client, sec_shares
        by_url = {"dei/": {"units": {"shares": list(dei)}}, "us-gaap/": {"units": {"shares": list(usgaap)}}}
        with patch.object(sec_client, "_get", side_effect=lambda url: next(v for k, v in by_url.items() if k in url)), \
             patch.object(sec_client, "_submissions", return_value=self.RECORD), \
             patch.object(sec_shares, "_shares_outstanding_from_cover", return_value=cover) as fromcover:
            return sec_shares.fetch_shares_outstanding_detail("0002021880", on=on), fromcover.called

    def test_the_balance_sheet_of_the_shell_is_not_todays_count(self):
        d, asked = self._detail(usgaap=self.SHELL, cover=self._cover())
        assert asked and d.by_class == {"A": 12_201_501.0, "B": 31_891_652.0} and d.as_of == "2026-10-31"

    def test_a_cover_tag_the_newest_report_no_longer_carries_has_stopped(self):
        d, asked = self._detail(dei=self.SHELL, cover=self._cover())
        assert asked and d.total == 44_093_153.0

    def test_the_cover_tag_of_the_newest_report_is_the_cover(self):
        d, asked = self._detail(dei=self.LIVE, cover=self._cover())
        assert not asked and (d.total, d.as_of, d.by_class) == (44_000_000.0, "2026-09-30", {})

    def test_beside_the_balance_sheet_tag_the_cover_is_always_asked(self):
        # Alphabet: the balance sheet's 12,294,000,000 is all classes together, the cover counts each
        d, asked = self._detail(usgaap=self.LIVE, cover=self._cover())
        assert asked and d.by_class == {"A": 12_201_501.0, "B": 31_891_652.0}

    def test_a_cover_without_counts_or_an_older_one_leaves_the_value(self):
        d, asked = self._detail(usgaap=self.SHELL, cover=None)
        assert asked and d.total == 1000.0
        d, _ = self._detail(usgaap=self.SHELL, cover=self._cover("2026-03-30"))
        assert d.total == 1000.0
        d, _ = self._detail(usgaap=self.SHELL, cover=self._cover("2026-03-31"))      # the same day: the cover, per class
        assert d.total == 44_093_153.0

    def test_a_cover_with_a_class_that_is_no_ordinary_share_leaves_the_value(self):
        # Sunoco's cover: 136,896,738 "SUN" units beside 67,927,978 unnamed ones — which is the common unit?
        from app.scraper.sec_shares import SharesOutstanding
        mixed = SharesOutstanding(204_824_716.0, "2026-10-31", {"": 67_927_978.0, "SUN": 136_896_738.0})
        d, asked = self._detail(usgaap=self.LIVE, cover=mixed)
        assert asked and (d.total, d.by_class) == (44_000_000.0, {})
        got, = self._at(["2026-11-16"], usgaap=self.LIVE, covers={"2026-11-04": mixed})
        assert (got.total, got.by_class) == (44_000_000.0, {})

    def test_a_20f_filers_value_stands(self):
        annual = [{"end": "2025-12-31", "val": 790_812_316, "form": "20-F", "accn": "0001-26-000003"}]
        d, asked = self._detail(usgaap=annual, cover=self._cover())
        assert not asked and d.total == 790_812_316.0 and d.foreign
        got, = self._at(["2026-11-16"], usgaap=annual)
        assert got.total == 790_812_316.0 and got.foreign

    def test_a_series_without_accession_numbers_stands(self):
        bare = [{"end": "2026-03-31", "val": 1000, "form": "10-Q"}]
        d, asked = self._detail(usgaap=bare, cover=self._cover())
        assert not asked and d.total == 1000.0

    def test_no_report_no_question(self):
        import httpx
        from app.scraper import sec_client, sec_shares
        series = [("2026-03-31", 1000, "10-Q", "0001-26-000003")]
        empty = {"filings": {"recent": {"form": ["8-K"], "filingDate": ["2026-11-10"], "accessionNumber": ["x"], "primaryDocument": ["k.htm"]}}}
        with patch.object(sec_client, "_submissions", return_value=empty):
            assert not sec_shares._stopped("0002021880", "us-gaap/CommonStockSharesOutstanding", series)
        with patch.object(sec_client, "_submissions", side_effect=httpx.ConnectError("down")):
            assert not sec_shares._stopped("0002021880", "us-gaap/CommonStockSharesOutstanding", series)

    # ── the count of a day ───────────────────────────────────────────

    def _at(self, days, dei=(), usgaap=(), covers=None):
        from app.scraper import sec_client, sec_shares
        by_url = {"dei/": {"units": {"shares": list(dei)}}, "us-gaap/": {"units": {"shares": list(usgaap)}}}
        covers = covers or {"2026-11-04": self._cover(), "2026-05-06": None}

        def newest(cik, forms, before=None, read=None):
            filed = next(d for d in ("2026-11-04", "2026-05-06") if d <= before)
            return ("10-Q", filed, filed)

        def counts(facts, html, foreign=False):
            return covers[html]
        with patch.object(sec_client, "_get", side_effect=lambda url: next(v for k, v in by_url.items() if k in url)), \
             patch.object(sec_client, "_submissions", return_value=self.RECORD), \
             patch.object(sec_shares, "_newest_report", side_effect=newest), \
             patch.object(sec_shares, "cover_facts", side_effect=lambda html: {}), \
             patch.object(sec_shares, "cover_counts", side_effect=counts):
            over = sec_shares.SharesOverTime("0002021880")
            return [over.at(day) for day in days]

    def test_the_count_of_a_day_is_the_covers_once_the_report_is_filed(self):
        before, after = self._at(["2026-11-03", "2026-11-16"], dei=self.SHELL)
        assert (before.total, before.as_of) == (1000.0, "2026-03-31")          # the report of May carried the tag
        assert after.by_class == {"A": 12_201_501.0, "B": 31_891_652.0} and after.as_of == "2026-10-31"

    def test_a_days_cover_is_never_dated_before_the_value_it_replaces(self):
        got, = self._at(["2026-11-16"], usgaap=self.SHELL, covers={"2026-11-04": self._cover("2026-03-30")})
        assert got.total == 1000.0

    def test_a_live_cover_tag_reads_no_document(self):
        from app.scraper import sec_client, sec_shares
        with patch.object(sec_client, "_get", return_value={"units": {"shares": self.LIVE}}), \
             patch.object(sec_client, "_submissions", return_value=self.RECORD), \
             patch.object(sec_shares, "_newest_report") as newest:
            assert sec_shares.SharesOverTime("0002021880").at("2026-11-16").total == 44_000_000.0
        assert not newest.called

    def test_the_report_asked_about_is_the_one_of_the_day(self):
        # in June the newest report was May's, which carried the tag: nothing to read
        from app.scraper import sec_client, sec_shares
        with patch.object(sec_client, "_get", return_value={"units": {"shares": self.SHELL}}), \
             patch.object(sec_client, "_submissions", return_value=self.RECORD), \
             patch.object(sec_shares, "_newest_report") as newest:
            assert sec_shares.SharesOverTime("0002021880").at("2026-06-01").total == 1000.0
        assert not newest.called


class TestOneHoldingPerFiler:
    """Findings item 340: a filer reports a position per share class and the
    graph keeps one holding per filer — the class written last stood. 152 of
    Berkshire's 358 13F filers on dev were short by the other class."""

    BRK = dict(total=1_404_286_070.0, as_of="2026-10-28", by_class={"A": 480_476.0, "B": 1_403_805_594.0})

    def _detail(self, **kw):
        from app.scraper import sec_shares
        return sec_shares.SharesOutstanding(**{**self.BRK, **kw})

    def _pos(self, title, shares, usd=None, cik="0000895421", **kw):
        return {"filer_cik": cik, "filer_name": "MORGAN STANLEY", "share_class": title, "shares": shares,
                "value_usd": usd, "period": "2026-09-30", "receipt": False, "other_security": False, **kw}

    def _one(self, *positions, detail=None):
        from app.scraper import sec_shares
        got = sec_shares.one_holding_per_filer(detail if detail is not None else self._detail(), list(positions))
        assert len(got) == 1
        return got[0]["shares"], got[0]["value_usd"], got[0]["share_class"]

    def test_the_classes_add_up_whichever_comes_last(self):
        # Morgan Stanley's rows, as filed
        a, b = self._pos("CL A", 809, 604_327_045), self._pos("CL B NEW", 27_492_470, 13_689_876_628)
        assert self._one(b, a) == (27_493_279, 14_294_203_673, "CL B NEW, CL A")
        assert self._one(a, b) == (27_493_279, 14_294_203_673, "CL A, CL B NEW")

    def test_one_position_is_left_as_it_is(self):
        from app.scraper import sec_shares
        p = self._pos("CL A", 5, 3_700_000)
        assert sec_shares.one_holding_per_filer(self._detail(), [p]) == [p]

    def test_filers_stay_apart_and_in_order(self):
        from app.scraper import sec_shares
        got = sec_shares.one_holding_per_filer(self._detail(), [
            self._pos("CL A", 1, cik="2"), self._pos("CL A", 2, cik="1"), self._pos("CL B", 10, cik="2")])
        assert [(h["filer_cik"], h["shares"]) for h in got] == [("2", 11), ("1", 2)]

    def test_a_missing_value_or_title_is_not_made_up(self):
        assert self._one(self._pos("CL A", 1), self._pos(None, 2)) == (3, None, "CL A")
        assert self._one(self._pos(None, 1, 7), self._pos(None, 2)) == (3, 7, None)

    def test_preferred_stock_and_warrants_are_no_shares(self):
        # a filer whose preferred position is worth more than its common one
        com, pfd = self._pos("COM", 100, 5_000), self._pos("PERP PFD CNV A", 40, 48_000, other_security=True)
        assert self._one(com, pfd) == (100, 5_000, "COM")
        assert self._one(pfd, com) == (100, 5_000, "COM")

    def test_a_filer_of_other_securities_alone_keeps_its_largest(self):
        w = self._pos("*W EXP 08/03/202", 900, 10, other_security=True)
        pfd = self._pos("PFD I", 40, 4_000, other_security=True)
        assert self._one(w, pfd) == self._one(pfd, w) == (40, 4_000, "PFD I")

    def test_a_domestic_issuers_depositary_share_is_its_preferred_stock(self):
        # Alphabet's "DEP SHS RP1/20 A": a twentieth of a convertible preferred share
        dep = self._pos("DEP SHS RP1/20 A", 50, 90_000, receipt=True)
        assert self._one(dep, self._pos("CAP STK CL C", 10, 3_000), self._pos("CAP STK CL A", 20, 6_000)) \
            == (30, 9_000, "CAP STK CL C, CAP STK CL A")

    def test_a_foreign_issuers_receipts_and_shares_are_not_added(self):
        tsm = self._detail(foreign=True, by_class={})
        ads, com = self._pos("SPONSORED ADS", 10, 3_000, receipt=True), self._pos("COM", 20, 1_200)
        assert self._one(ads, com, detail=tsm) == (10, 3_000, "SPONSORED ADS")
        assert self._one(com, {**ads, "value_usd": 900}, detail=tsm) == (20, 1_200, "COM")

    def test_two_receipt_programmes_are_not_added(self):
        # Petrobras: ADSs on the common and on the preferred share
        pbr = self._detail(foreign=True, by_class={})
        assert self._one(self._pos("SP ADR NON VTG", 30, 400, receipt=True),
                         self._pos("SPONSORED ADR", 20, 500, receipt=True), detail=pbr) == (20, 500, "SPONSORED ADR")

    def test_an_issuer_without_a_count_adds_up_all_the_same(self):
        # SpaceX before its 10-Q: counts without a percentage
        from app.scraper import sec_shares
        [h] = sec_shares.one_holding_per_filer(None, [self._pos("CLASS A", 3, 30), self._pos("CL B", 4, 40)])
        assert (h["shares"], h["value_usd"]) == (7, 70)

    def test_nothing_divides_what_is_no_share(self):
        from app.scraper import sec_shares
        assert sec_shares.total_for_13f(self._detail(), self._pos("PFD", 1, other_security=True)) is None
        assert sec_shares.total_for_13f(self._detail(), self._pos("CL A", 1)) == 1_404_286_070.0


def _registered(*rows):
    """A cover's table of registered securities: (title, trading symbol) of each, None where it has none."""
    return "".join(
        f'<td><ix:nonNumeric contextRef="c-{i}" name="dei:Security12bTitle" id="t{i}">{title}</ix:nonNumeric></td>'
        + (f'<td><ix:nonNumeric contextRef="c-{i}" name="dei:TradingSymbol" id="s{i}">{symbol}</ix:nonNumeric></td>' if symbol
           else f'<td><ix:nonNumeric contextRef="c-{i}" name="dei:NoTradingSymbolFlag" format="ixt:fixed-true" id="n{i}">&#8212;</ix:nonNumeric></td>')
        for i, (title, symbol) in enumerate(rows))


class TestTheClassesAnybodyCanBuy:
    """`listed_classes`, from the table of registered securities on a 10-Q's cover (findings item 474)."""

    def test_two_classes_with_a_symbol_each(self):
        """Zillow's: Class B is its founders', and not registered."""
        cover = _registered(("Class A Common Stock, par value $0.0001 per share", "ZG"),
                            ("Class C Capital Stock, par value $0.0001 per share", "Z"))
        assert sec_shares.listed_classes(cover) == (("A", "Class A Common Stock, par value $0.0001 per share"),
                                                    ("C", "Class C Capital Stock, par value $0.0001 per share"))

    def test_what_is_no_class_of_shares_is_left_out(self):
        """Alphabet's preferred stock and notes, a blank-check company's warrants and units."""
        cover = _registered(
            ("Class&#160;A Common <b>Stock</b>, $0.001 par value", "GOOGL"), ("Class C Capital Stock, $0.001 par value", "GOOG"),
            ("Depositary Shares, each representing a 1/20th interest in a share of 6.25% of Series A Mandatory Convertible Preferred "
             "Stock, par value $0.001", "GOOGM"), ("2.375% Senior Notes due 2028", None),
            ("Warrants, each exercisable for one share of Class D Common Stock", "ACMW"), ("Units, each of one Class E ordinary share", "ACMU"),
            ("Rights to purchase Class F Common Stock", "ACMR"), ("Series G Preferred Stock", "ACMP"), ("Income Securities due 2067", "ACMI"))
        assert sec_shares.listed_classes(cover) == (("A", "Class A Common Stock, $0.001 par value"), ("C", "Class C Capital Stock, $0.001 par value"))

    @pytest.mark.parametrize("symbol", [None, "None", "N/A", "NA", ""])
    def test_a_class_without_a_symbol_does_not_trade(self, symbol):
        cover = _registered(("Class A Common Stock", "ACME"), ("Class B Common Stock", symbol))
        assert sec_shares.listed_classes(cover) == (("A", "Class A Common Stock"),)

    def test_common_shares_without_a_letter(self):
        assert sec_shares.listed_classes(_registered(("Common Stock, $0.01 par value", "MOG.A"))) == (("", "Common Stock, $0.01 par value"),)
        assert sec_shares.listed_classes("<p>nothing</p>") == ()

    def test_they_come_with_the_count_of_a_company_at_home(self):
        counts = ('<xbrli:context id="a"><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassAMember'
                  '</xbrldi:explicitMember><xbrli:instant>2026-10-31</xbrli:instant></xbrli:context>'
                  '<xbrli:context id="b"><xbrldi:explicitMember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClassBMember'
                  '</xbrldi:explicitMember><xbrli:instant>2026-10-31</xbrli:instant></xbrli:context>'
                  '<ix:nonFraction name="dei:EntityCommonStockSharesOutstanding" contextRef="a">207,876,222</ix:nonFraction>'
                  '<ix:nonFraction name="dei:EntityCommonStockSharesOutstanding" contextRef="b">30,024,017</ix:nonFraction>')
        cover = counts + _registered(("Class A Common Stock", "LEN"), ("Class B Common Stock", "LEN.B"))
        at_home, abroad = (sec_shares._on_the_cover((form, "2026-12-20", cover)) for form in ("10-Q", "20-F"))
        assert at_home.by_class == abroad.by_class == {"A": 207876222.0, "B": 30024017.0}
        assert at_home.listed == (("A", "Class A Common Stock"), ("B", "Class B Common Stock")) and abroad.listed == ()

    def test_they_survive_the_way_through_a_dict(self):
        detail = sec_shares.SharesOutstanding(3.0, None, {"A": 1.0, "B": 2.0}, listed=(("A", "Class A"), ("B", "Class B")))
        assert sec_shares._as_detail(dataclasses.asdict(detail)) == detail
