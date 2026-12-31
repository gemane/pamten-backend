"""A statement whose count and percent cannot both be true (findings item
289): the issuer's own count of the class says so, the statement stays as
filed, and the holding carries the mark — through the reader, the writer and
both sides that write a holding."""
import copy
from unittest.mock import patch

import pytest

from app.ownership_summary import _ownership_summary
from app.scraper import company_share, merger_share, sec_13dg, sec_writer
from app.scraper.sec_shares import SharesOutstanding


def _st(name, filed, pct, shares, cls="Common Stock", **more):
    return {"investor_name": name, "investor_cik": name, "file_date": filed, "event_date": filed,
            "stake_percent": pct, "shares": shares, "shares_outstanding": round(shares / pct * 100),
            "share_class": cls, **more}


def _at(total, by_class=None, **more):
    return lambda day: SharesOutstanding(float(total), "2026-03-01", dict(by_class or {}), **more)


def _marks(filings, count_at, issuer="Kraft Heinz Co"):
    sec_13dg._restate_against_newest_denominator(filings, count_at=count_at, issuer=issuer)
    return [f["count_contradicts_percent"] for f in filings]


KHC = 1_212_833_289


def _berkshire():
    return _st("Berkshire Hathaway Inc", "2026-02-14", 26.85, 325_634_818)


class TestTheRule:
    def test_the_four_slips_on_dev(self):
        # 'Link Co': 1 share of Kraft Heinz as 10 % — the company counts 1.21 bn, and Berkshire's numbers come to that
        assert _marks([_st("Link Co", "2026-04-03", 10.0, 1), _berkshire()], _at(KHC)) == [True, False]
        # San Bernardino: 4,784,006.000 shares typed without the point, 7.2 % of 65.8 M
        kbdc = [_st("San Bernardino", "2026-12-04", 7.2, 4_784_006_000), _st("Another Fund", "2026-02-13", 6.1, 4_014_000)]
        assert _marks(kbdc, _at(65_804_559), "Kayne Anderson BDC, Inc.") == [True, False]
        # Bunch: 34,276,133 of 13 M Class A shares "0.7 %" — his co-filer files the same slip, a fund the class
        twfg = [_st("Richard F. Bunch III", "2026-08-14", 0.7, 34_276_133, "Class A Common Stock"),
                _st("Bunch Family Holdings", "2026-08-14", 0.7, 33_706_604, "Class A Common Stock"),
                _st("Capital Research", "2026-02-13", 8.61, 1_119_000, "Class A Common Stock")]
        assert _marks(twfg, _at(56_000_000, {"A": 12_997_112, "B": 43_000_000}), "TWFG, Inc.") == [True, True, False]
        # Ranger: the percent in the count's box
        exc = [_st("Ranger", "2025-12-29", 3.9, 3, "Class A, Common Stock"),
               _st("BlackRock", "2025-11-08", 9.3, 2_980_000, "Class A Common Stock")]
        assert _marks(exc, _at(114_000_000, {"A": 32_045_511, "B": 82_000_000}), "Excelerate Energy, Inc.") == [True, False]

    def test_numbers_that_agree_are_no_slip(self):
        assert _marks([_berkshire(), _st("3G", "2026-02-14", 8.1, 98_000_000)], _at(KHC)) == [False, False]

    @pytest.mark.parametrize("factor, marked", [(99, False), (101, True), (1 / 99, False), (1 / 101, True)])
    def test_the_line_is_a_hundred_fold(self, factor, marked):
        # exact totals: the statements write them, so each range is that number
        f = {**_st("X", "2026-04-03", 10.0, 1_000_000), "shares_outstanding": 10_000_000, "total_stated": True}
        w = {**_st("W", "2026-04-03", 10.0, 1_000_000 / factor), "shares_outstanding": 10_000_000 / factor,
             "total_stated": True}
        assert _marks([f, w], _at(10_000_000 / factor)) == [marked, False]

    def test_a_split_or_a_depositary_ratio_is_not_one(self):
        # a count from before a 20-for-1 split beside a holder who counts after it
        fs = [_st("Old Holder", "2026-04-03", 6.0, 3_000_000), _st("New Holder", "2026-04-03", 6.0, 60_000_000)]
        assert _marks(fs, _at(1_000_000_000)) == [False, False]


class TestTheIssuersCountNeedsASecondHolder:
    """13 of the 21 holdings on dev that far from their issuer's count were
    right: the count was another measure, or another company's."""

    def test_a_lone_holder_is_not_judged(self):
        # T. Rowe Price on HMH Holding: 2,731,448 shares, 22.4 %, where the count read is 1,000
        asked = []
        hmh = [_st("T. Rowe Price", "2026-11-16", 22.4, 2_731_448)]
        at = lambda day: asked.append(day) or SharesOutstanding(1_000.0, "2026-09-30", {})   # noqa: E731
        assert sec_13dg._count_contradicts_percent(hmh[0], hmh, at, False, "HMH Holding Inc") is False
        assert asked == []                                    # … and nothing was asked for it
        assert _marks(hmh, at) == [False]

    def test_holders_who_agree_with_each_other_outvote_the_count(self):
        # Constellation Brands: five holders imply 173 M shares, the count read is its 26,197 Class 1 shares
        stz = [_st("Capital World Investors", "2026-05-14", 7.2, 12_494_131),
               _st("Vanguard Capital Management", "2026-04-29", 6.05, 10_490_856),
               _st("Berkshire Hathaway", "2026-05-15", 0.4, 632_890)]
        assert _marks(stz, _at(26_197)) == [False, False, False]

    def test_the_count_judges_nobody_when_no_holder_comes_to_it(self):
        # two holders a hundred-fold apart, and the count read (26,197) is near neither
        stz = [_st("Capital World Investors", "2026-05-14", 7.2, 12_494_131),
               _st("Somebody Else", "2026-05-14", 7.2, 124_941)]
        assert _marks(stz, _at(26_197)) == [False, False]
        # … nor when the holder who comes to it holds another class
        twfg = [_st("Richard F. Bunch III", "2026-08-14", 0.7, 34_276_133, "Class A Common Stock"),
                _st("A Fund", "2026-02-13", 6.0, 2_580_000, "Class B Common Stock")]
        assert _marks(twfg, _at(56_000_000, {"A": 12_997_112, "B": 43_000_000})) == [False, False]

    def test_a_co_filer_of_the_same_slip_is_no_witness(self):
        twfg = [_st("Richard F. Bunch III", "2026-08-14", 0.7, 34_276_133, "Class A Common Stock"),
                _st("Bunch Family Holdings", "2026-08-14", 0.7, 33_706_604, "Class A Common Stock")]
        assert _marks(twfg, _at(56_000_000, {"A": 12_997_112, "B": 43_000_000})) == [False, False]

    def test_the_issuer_is_asked_only_for_a_statement_far_from_another_holders(self):
        asked = []
        at = lambda day: asked.append(day) or SharesOutstanding(float(KHC), "2026-03-01", {})   # noqa: E731
        sec_13dg._count_contradicts_percent(_berkshire(), [_berkshire(), _st("3G", "2026-02-14", 8.1, 98_000_000)],
                                            at, False, "Kraft Heinz Co")
        assert asked == []


class TestWhatIsNotJudged:
    def test_only_by_the_count_of_that_class(self):
        # 182,140 Class A shares are 38.4 % of Berkshire's Class A, whatever its Class B counts
        brk = [_st("Warren E. Buffett", "2026-02-14", 38.4, 182_140, "Class A Common Stock"),
               _st("A Fund", "2026-02-14", 6.0, 78_000_000, "Class B Common Stock")]
        assert _marks(brk, _at(1_300_000_000, {"A": 474_000, "B": 1_299_526_000}), "Berkshire Hathaway Inc") == [False, False]
        # … and where the issuer counts no class of that letter, nothing is said
        other = [_st("X", "2026-02-14", 38.4, 182, "Class C Common Stock"),
                 _st("Y", "2026-02-14", 6.0, 78_000_000, "Class C Common Stock")]
        assert _marks(other, _at(1_300_000_000, {"A": 474_000, "B": 1_299_526_000})) == [False, False]

    def test_a_holder_of_all_of_it_says_what_the_class_is(self):
        # Roche after the merger: 101 shares are 100 % of Foundation Medicine, which counted 37 M before
        fmi = [_st("Roche Holding Ltd", "2018-07-31", 100.0, 101), _st("A Fund", "2018-02-14", 5.3, 1_973_000)]
        assert _marks(fmi, _at(37_240_138)) == [False, False]
        assert _marks([{**fmi[0], "stake_percent": 99.0, "shares_outstanding": 102}, fmi[1]], _at(37_240_138)) == [True, False]

    def test_another_security_is_not_measured_by_the_companys_shares(self):
        pref = [_st("Wells Fargo", "2026-02-14", 76.84, 1_500, "Preferred Shares"), _st("A Fund", "2026-02-14", 6.0, 3_600_000)]
        assert _marks(pref, _at(60_000_000), "Nuveen Municipal High Income") == [False, False]
        # one fund of an umbrella company: its shares are not the company's 9 bn
        fund = [_st("FMR LLC", "2026-02-14", 12.1, 400_000, "MSCI Chile ETF Class A Shares"),
                _st("A Fund", "2026-02-14", 6.0, 540_000_000, "MSCI Chile ETF Class A Shares")]
        classes = _at(9_000_000_000, {"A": 9_000_000_000})
        assert _marks(copy.deepcopy(fund), classes, "iShares, Inc.") == [False, False]
        with patch.object(sec_13dg.security_kind, "kind", return_value=None):          # by the count alone
            assert _marks(copy.deepcopy(fund), classes, "iShares, Inc.") == [True, False]

    def test_a_foreign_issuer_counts_shares_where_holders_may_count_receipts(self):
        fs = [_st("Link Co", "2026-04-03", 10.0, 1), _berkshire()]
        assert _marks(fs, _at(KHC, foreign=True)) == [False, False]

    def test_an_exit_states_no_position_and_bears_nobody_out(self):
        assert _marks([_st("Link Co", "2026-04-03", 10.0, 1, until="2026-05-01"), _berkshire()], _at(KHC)) == [False, False]
        assert _marks([_st("Link Co", "2026-04-03", 10.0, 1), {**_berkshire(), "until": "2026-05-01"}], _at(KHC)) == [False, False]

    def test_without_the_issuers_count_nothing_is_said(self):
        assert _marks([_st("Link Co", "2026-04-03", 10.0, 1), _berkshire()], None) == [False, False]
        assert _marks([_st("Link Co", "2026-04-03", 10.0, 1), _berkshire()], lambda day: None) == [False, False]


class TestASlipGivesNoTotal:
    """The newest statement of the class is the slip, and it writes its
    "total" outright: 66 bn shares. Taken for the class's, it stood between
    every older holder and the total a real statement gives."""

    @staticmethod
    def _kbdc():
        slip = {**_st("San Bernardino", "2026-12-04", 7.2, 4_784_006_000), "total_stated": True}
        newer = {**_st("Fund A", "2026-08-13", 6.1, 4_014_078), "shares_outstanding": 65_804_559, "total_stated": True}
        older = {**_st("Fund B", "2025-02-13", 8.0, 4_800_000), "shares_outstanding": 60_000_000, "total_stated": True}
        return slip, newer, older

    COUNT = staticmethod(lambda day: SharesOutstanding(65_804_559.0, "2025-01-31", {}) if day >= "2025-01-31" else None)

    def test_the_older_holder_is_divided_by_the_real_total(self):
        slip, newer, older = self._kbdc()
        assert _marks([slip, newer, older], self.COUNT, "Kayne Anderson BDC, Inc.") == [True, False, False]
        assert (slip["stake_percent"], slip["denominator_date"]) == (7.2, None)        # as filed
        assert older["stake_percent"] == pytest.approx(7.2943, abs=0.001)             # 4.8 M of 65.8 M
        assert older["denominator_date"] == "2026-08-13"

    def test_with_the_slip_among_the_totals_nobody_was(self):
        slip, newer, older = self._kbdc()
        with patch.object(sec_13dg, "_count_contradicts_percent", return_value=False):
            sec_13dg._restate_against_newest_denominator([slip, newer, older], count_at=self.COUNT)
        assert (older["stake_percent"], older["denominator_date"]) == (8.0, None)


class TestTheWriter:
    URL = "https://www.sec.gov/Archives/edgar/data/1/000165279526000006/x-index.htm"

    @classmethod
    def _bag(cls, held=None, **kw):
        """The mark as written onto the pair's edge (``held``), or onto a new one."""
        seen = {}
        with patch("app.scraper.sec_writer.record_claim"), patch("app.scraper.sec_writer.db"), \
             patch("app.scraper.sec_writer._own_edge", return_value=({"r": held}, "") if held else (None, "")), \
             patch("app.scraper.sec_writer.owns_props", side_effect=lambda **b: seen.update(b) or (_ for _ in ()).throw(StopIteration)), \
             patch("app.scraper.sources.edge_writes_suppressed", return_value=False):
            with pytest.raises(StopIteration):
                sec_writer._write_owns_sec(owner_id="sec:1", owned_id="sec:2", source_id="sec-edgar",
                                           ownership_type="minority", file_date="2026-04-03", filing_type="13D",
                                           source_url=cls.URL, stake_percent=10.0, shares=1, **kw)
        return seen["count_contradicts_percent"]

    def test_true_or_unset(self):
        assert self._bag(count_contradicts_percent=True) is True
        assert self._bag() is None
        assert self._bag(count_contradicts_percent=False) is None

    def test_an_ended_holding_carries_none(self):
        assert self._bag(count_contradicts_percent=True, until="2026-06-01") is None

    def test_a_later_write_of_the_same_statement_keeps_the_verdict(self):
        # the holder's own scrape reads one statement, the table pass a handful: neither can judge
        marked = {"source_url": self.URL.replace("/1/", "/7/"), "shares": 1, "count_contradicts_percent": True}
        for side in ({"filed_figure_only": True}, {}):
            assert self._bag(held=marked, **side) is True
            assert self._bag(held={**marked, "count_contradicts_percent": None}, **side) is None
            assert self._bag(held={**marked, "shares": 2}, **side) is None                    # another count
            assert self._bag(held={**marked, "source_url": self.URL.replace("26000006", "26000007")}, **side) is None

    def test_a_write_that_says_it_needs_no_word_of_the_edge(self):
        assert self._bag(held={"source_url": self.URL, "shares": 1}, count_contradicts_percent=True) is True

    def test_both_sides_hand_it_to_the_writer(self):
        with patch("app.scraper.sec_writer._upsert_owns_sec") as write:
            sec_writer.upsert_filer_holding("a", "b", "sec", {"stake_percent": 10.0, "count_contradicts_percent": True})
            sec_writer.upsert_filer_holding("a", "b", "sec", {"stake_percent": 10.0})
        assert [c.kwargs["count_contradicts_percent"] for c in write.call_args_list] == [True, False]


class TestWhatReadsTheMark:
    @staticmethod
    def _o(pct, **rel):
        return {"owner": {"id": f"o{pct}"}, "relationship": {"stake_percent": pct, **rel}}

    def test_the_summary_lists_the_holder_and_adds_up_the_others(self):
        s = _ownership_summary([self._o(27.5), self._o(10.0, count_contradicts_percent=True)])
        assert (s["disclosed_pct"], s["contradicted_owners"], s["free_float_pct"]) == (27.5, 1, 72.5)
        s = _ownership_summary([self._o(27.5), self._o(10.0)])
        assert (s["disclosed_pct"], s["contradicted_owners"], s["free_float_pct"]) == (37.5, 0, 62.5)

    def test_it_does_not_put_a_company_over_100(self):
        s = _ownership_summary([self._o(95.0), self._o(10.0, count_contradicts_percent=True)])
        assert not s["exceeds_100"]

    def test_the_summary_says_it_beside_a_stale_holder_too(self):
        s = _ownership_summary([self._o(27.5), self._o(4.0, stale=True), self._o(10.0, count_contradicts_percent=True)])
        assert (s["disclosed_pct"], s["contradicted_owners"], s["stale_owners"]) == (27.5, 1, 1)

    def test_no_share_of_the_whole_company_from_such_a_count(self):
        edges = [{"rid": "#1:1", "shares": 1_119_000, "stake_percent": 8.61, "shares_outstanding": 12_997_112,
                  "share_class": "Class A Common Stock", "count_contradicts_percent": mark} for mark in (True, None)]
        with patch("app.db.arcadedb.run_sql", return_value=edges):
            out = company_share.mark_issuer("sec:1", {"A": 12_997_112, "B": 43_000_000}, "2026-03-01", dry_run=True)
        assert out["set"] == 1

    def test_no_merger_estimate_from_such_a_count(self):
        edge = {"filing_type": "13G", "event_date": "2026-01-01", "denominator_date": "2026-09-01",
                "holder_cik": "0000000001", "stake_percent": 5.0}
        mergers = [{"day": "2026-05-01"}]
        assert merger_share.eligible(edge, mergers) == mergers[0]
        assert merger_share.eligible({**edge, "count_contradicts_percent": True}, mergers) is None
