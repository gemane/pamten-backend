"""Shares outstanding (app/scraper/sec_shares.py): the denominator is dated and per class.

Part of test_sec_edgar.py until 2026-11-25, when sec_edgar.py was split into modules."""
from unittest.mock import patch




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
            total = sec_shares.fetch_shares_outstanding("0001067983", on="2026-10-10")
        assert d == cover and fromcover.called
        assert total == 1_408_523_611.0                      # the 13F path's bare total: the classes summed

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
        from app.scraper.sec_13dg_text import _pct_of
        from app.scraper.sec_insiders import stake_for
        assert _pct_of(3566.0, 514.0) is None
        assert _pct_of(514.0, 514.0) == 100.0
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
        return cover_counts(cover_facts(html), html)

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

    def _cover(self, form, html, on="2026-11-29"):
        from app.scraper import sec_client, sec_shares
        subs = {"filings": {"recent": {"form": ["6-K", form], "accessionNumber": ["0-1", "0-2"],
                                        "primaryDocument": ["a.htm", "b.htm"]}}}
        with patch.object(sec_client, "_submissions", return_value=subs), \
             patch.object(sec_client, "_get_text", return_value=html):
            return sec_shares._shares_outstanding_from_cover("0000917851", on)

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

    def test_a_20f_cover_that_stopped_is_not_the_current_count(self):
        assert self._cover("20-F", self.VALE, on="2027-06-01") is None     # counted 2025-12-31: 17 months
        assert self._cover("20-F", self.VALE, on="2027-03-01") is not None
        assert self._cover("10-K", self.VALE, on="2027-06-01") is not None  # a 10-K cover as before
        assert self._cover("40-F", self.VALE) is None                       # not a cover this reads

    def test_the_13f_total_refuses_a_20f_cover(self):
        from app.scraper import sec_client, sec_shares
        cover = sec_shares.SharesOutstanding(5_907_667_254.0, "2026-03-31", {}, underlying=True)
        with patch.object(sec_client, "_get", return_value={"units": {}}), \
             patch.object(sec_shares, "_shares_outstanding_from_cover", return_value=cover):
            assert sec_shares.fetch_shares_outstanding("0000313838") is None
            assert sec_shares.fetch_shares_outstanding_detail("0000313838") == cover

    def test_the_cover_is_asked_about_the_day_the_stake_is_computed_for(self):
        from app.scraper import sec_client, sec_shares
        with patch.object(sec_client, "_get", return_value={"units": {}}), \
             patch.object(sec_shares, "_shares_outstanding_from_cover", return_value=None) as fromcover:
            sec_shares.fetch_shares_outstanding_detail("0000313838", on="2027-06-01")
        assert fromcover.call_args.args == ("0000313838", "2027-06-01")
