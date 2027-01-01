"""A percentage stated as a ceiling — "Less than 5%" (findings item 291).

UBS's closing 13G/A on Baidu (0001362310-09-001998) and Columbia Wanger's on
Pool ("Less than 5% (closing filing)") were stored as holdings of exactly
5.0 %: at the 13D/G line, so under it for no rule, and shown as a 5 % holder.
The number stays the filing's; `stake_is_upper_bound` says what it is."""
from unittest.mock import patch

import pytest

from app.scraper import sec_13dg, sec_13dg_text, sec_client, sec_writer
from app.scraper.sec_holdings import _parse_holding_filing_text, fetch_filer_holdings

ROW = "11 PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW (9) {cell} 12 TYPE OF REPORTING PERSON BK"


def _cover(cell: str) -> str:
    return ("Baidu, Inc. (Name of Issuer) American Depositary Shares (Title of Class of Securities) 056752108 "
            "(CUSIP Number) 1 NAME OF REPORTING PERSON UBS AG 5 SOLE VOTING POWER Less than 5% "
            "9 AGGREGATE AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON Less than 5% " + ROW.format(cell=cell))


class TestTheReader:
    @pytest.mark.parametrize("cell, percent", [
        ("Less than 5%", 5.0),                                   # UBS → Baidu
        ("Less than 5% (closing filing)", 5.0),                  # Columbia Wanger → Pool, Cogent
        ("Less than 0.1% (see Item 4)", 0.1),                    # SAC Capital → Domino's
        ("Less than 1% (See Item 5)", 1.0),                      # Athena → Delta
        ("LESS THAN 5 %", 5.0),
        ("less  than 5 percent", 5.0),
        ("(see Item 4) Less than 5%", 5.0),
        ("<5%", 5.0),
        ("&lt; 5%", 5.0),
        ("Not more than 4.9%", 4.9),
        ("Fewer than 5%", 5.0),
    ])
    def test_a_ceiling_is_read_with_its_number(self, cell, percent):
        cover = _cover(cell)
        assert sec_13dg_text._parse_percent_from_text(cover) == percent
        assert sec_13dg_text.percent_is_upper_bound(cover) is True

    @pytest.mark.parametrize("cell, percent", [
        ("5.0%", 5.0),
        ("5%", 5.0),
        ("Approximately 6.1%", 6.1),                             # no figure is exact; no ceiling either
        ("(see below) 6.1%", 6.1),
        ("More than 5%", 5.0),
        ("See Item 4, less than half; 6.1%", 6.1),               # the words are not before the number
        ("4.9 3 %", 4.9),                                        # a footnote mark
        ("-0-", 0.0),
        ("Less than 0%", 0.0),                                   # says nothing: an exit, as before
        ("0.0%", 0.0),
    ])
    def test_a_figure_is_no_ceiling(self, cell, percent):
        cover = _cover(cell)
        assert sec_13dg_text._parse_percent_from_text(cover) == percent
        assert sec_13dg_text.percent_is_upper_bound(cover) is False

    def test_nothing_read_is_no_ceiling(self):
        assert sec_13dg_text.percent_is_upper_bound(None) is False
        assert sec_13dg_text.percent_is_upper_bound("") is False
        assert sec_13dg_text.percent_is_upper_bound("a cover with no percentage row") is False

    def test_the_row_that_gives_the_number_gives_the_word(self):
        # the cover's row states a figure; "less than" in a later row's cell is not its word
        cover = _cover("6.2%") + " Item 4(b) Percent of class represented by amount in row 9: less than 7%"
        assert sec_13dg_text.percent_is_upper_bound(cover) is False


INV = {"primary_url": "https://www.sec.gov/doc.txt", "investor_name": "UBS AG", "investor_cik": "0001114446",
       "form_type": "SC 13G/A", "accession": "0001362310-09-001998", "file_date": "2009-02-13"}


def _read(cell: str):
    with patch.object(sec_client, "_get_text", return_value=_cover(cell)), \
         patch.object(sec_13dg_text, "_issuer_matches", return_value=True):
        return sec_13dg._read_cover(dict(INV), "Baidu, Inc.", "0001329099", ["Baidu, Inc."])


class TestTheIssuerSide:
    def test_the_statement_carries_the_word(self):
        st = _read("Less than 5%")
        assert (st.pct, st.reported, st.upper_bound, st.shares) == (5.0, 5.0, True, None)

    def test_a_figure_does_not(self):
        assert _read("5.0%").upper_bound is False

    def test_a_stake_split_off_the_rows_is_no_ceiling(self):
        # the stake is then a division of counts, not the row's "less than"
        with patch.object(sec_client, "_get_text", return_value=_cover("Less than 5%")), \
             patch.object(sec_13dg_text, "_issuer_matches", return_value=True), \
             patch.object(sec_13dg_text, "_own_stake_and_voting", return_value=(1.2, 5.0)):
            st = sec_13dg._read_cover(dict(INV), "Baidu, Inc.", "0001329099", ["Baidu, Inc."])
        assert (st.pct, st.upper_bound) == (1.2, False)

    def test_a_structured_statement_states_a_number(self):
        assert sec_13dg._Statement().upper_bound is False


INDEX = ('<span class="companyName">Baidu, Inc. (Subject)</span> <a href="x">CIK=0001329099</a>'
         '<table><tr><td><a href="/Archives/edgar/data/1114446/a.txt">doc</a></td><td>SC 13G/A</td></tr></table>')


def _holding_row(cell: str) -> dict:
    pages = {sec_client._filing_index_url("0001114446", "0001362310-09-001998"): INDEX,
             "https://www.sec.gov/Archives/edgar/data/1114446/a.txt": _cover(cell)}
    with patch.object(sec_client, "_get_text", side_effect=lambda url, params=None: pages[url]):
        return _parse_holding_filing_text("0001114446", "0001362310-09-001998", "UBS AG", "SC 13G/A")


class TestTheFilerSide:
    def test_the_same_cover_reads_the_same(self):
        row = _holding_row("Less than 5%")
        assert (row["percent"], row["stake"], row["upper_bound"]) == (5.0, 5.0, True)
        assert _holding_row("5.0%")["upper_bound"] is False

    def test_the_holdings_list_passes_it_on(self):
        subs = {"filings": {"recent": {"form": ["SC 13G/A"], "accessionNumber": ["0001362310-09-001998"],
                                       "filingDate": ["2009-02-13"], "primaryDocument": ["a.txt"]}, "files": []}}
        with patch("app.scraper.sec_client._submissions", return_value=subs), \
             patch("app.scraper.sec_holdings._parse_holding_filing_text",
                   side_effect=lambda *a, **k: _holding_row("Less than 5%")):
            [holding] = fetch_filer_holdings("0001114446")
        assert (holding["stake_percent"], holding["stake_is_upper_bound"]) == (5.0, True)

    def test_the_one_write_hands_it_to_the_writer(self):
        with patch("app.scraper.sec_writer._upsert_owns_sec") as write:
            sec_writer.upsert_filer_holding("ubs", "bidu", "sec", {"stake_percent": 5.0, "stake_is_upper_bound": True})
            sec_writer.upsert_filer_holding("ubs", "bidu", "sec", {"stake_percent": 5.0})
        assert [c.kwargs["stake_is_upper_bound"] for c in write.call_args_list] == [True, False]


class TestTheWriter:
    """What `_upsert_owns_sec` hands the claim and the edge."""

    @staticmethod
    def _write(**kw):
        seen = {}
        with patch("app.scraper.sec_writer.record_claim", side_effect=lambda **c: seen.update(claim=c)), \
             patch("app.scraper.sources.edge_writes_suppressed", return_value=True):
            sec_writer._upsert_owns_sec(owner_id="sec:1", owned_id="sec:2", source_id="sec-edgar", ownership_type="minority",
                                        file_date="2009-02-13", filing_type="13G/A",
                                        source_url="https://www.sec.gov/x-index.htm", **kw)
        return seen["claim"]["stake_is_upper_bound"]

    def test_a_ceiling_is_true_and_a_figure_is_unset(self):
        assert self._write(stake_percent=5.0, stake_is_upper_bound=True) is True
        assert self._write(stake_percent=5.0) is None
        assert self._write(stake_percent=5.0, stake_is_upper_bound=False) is None

    def test_no_number_no_ceiling(self):
        assert self._write(stake_percent=None, stake_is_upper_bound=True) is None

    def test_a_recalculated_stake_is_a_figure(self):
        assert self._write(stake_percent=4.2, stake_is_upper_bound=True, shares=100, shares_outstanding=2_381,
                           denominator_date="2009-06-30", filed_stake_percent=5.0) is None


class TestTheWordReachesTheWriterFromTheIssuerSide:
    def test_the_filing_row_carries_it(self):
        from tests.scraper.test_sec_ownership_one_statement import _both
        real = sec_13dg._read_structured

        def bound(*a, **k):
            st = real(*a, **k)
            if st is not None:
                st.upper_bound = True
            return st
        assert [f["stake_is_upper_bound"] for f in _both()] == [False]
        with patch.object(sec_13dg, "_read_structured", side_effect=bound):
            assert [f["stake_is_upper_bound"] for f in _both()] == [True]
