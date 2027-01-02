"""What a holder's own quarterly list says of a holding whose statement speaks for
today no more (`app/scraper/own_lists.py`), and how one manager's lists are read
(`sec_13f.fetch_13f_filings`, `fetch_13f_list`, `managers_listing`)."""
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from app import former_names
from app.scraper import own_lists, sec_13f
from app.scraper.sec_shares import SharesOutstanding
from tests.scraper.edgar_13f import Edgar13F

ACME, SOLAR = ("ACME CORP", "COM", "000360206"), ("FIRST SOLAR INC", "COM", "336433107", 5)
ME, DEC, MAR, JUN, SEP = "301", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"
FILED = {"2013-03-31": "2013-05-10", "2025-09-30": "2025-11-12", DEC: "2026-02-10", MAR: "2026-05-12", JUN: "2026-08-12", SEP: "2026-11-12"}


def a_list(quarter, *rows, cik=ME, **cover):
    """One manager's list of a quarter: (cik, filing day, rows, quarter, what its cover says)."""
    return cik, FILED[quarter], [*rows], quarter, cover


def others(*quarters, row=(*ACME, 7), n=3):
    """The lists of ``n`` other managers that name the security."""
    return [a_list(q, row, cik=str(900 + i)) for q in quarters for i in range(n)]


class TestTheListsOfOneManager:
    def test_the_newest_filing_of_each_quarter(self):
        edgar = Edgar13F([a_list(SEP, (*ACME, 5)), a_list(JUN, (*ACME, 4)), (ME, "2026-11-20", [(*ACME, 3)], JUN, "RESTATEMENT"),
                          a_list(SEP, (*ACME, 9), cik="302")])
        with edgar.serve():
            found = sec_13f.fetch_13f_filings("0000000301")
        assert {q: (f["accession"][-1], f["filer_cik"], len(f.get("before", ()))) for q, f in found.items()} == {SEP: ("0", ME, 0), JUN: ("2", ME, 1)}

    def test_from_a_quarter_on_and_no_list_that_is_text(self):
        filings = [a_list(q, (*ACME, 5)) for q in (SEP, JUN, MAR, "2013-03-31")]
        with Edgar13F(filings).serve():
            assert set(sec_13f.fetch_13f_filings(ME, since=JUN)) == {SEP, JUN}
            assert set(sec_13f.fetch_13f_filings(ME)) == {SEP, JUN, MAR}

    def test_a_notice_is_no_list(self):
        """Another manager reports for this one, and it says so: a 13F-NT has no table."""
        with Edgar13F([a_list(SEP, form="13F-NT"), a_list(JUN, (*ACME, 4))]).serve():
            assert set(sec_13f.fetch_13f_filings(ME)) == {JUN}

    def test_they_are_asked_for_from_the_oldest_statement_on(self):
        filings = [a_list(q, (*ACME, 5)) for q in (SEP, JUN, MAR, DEC)]
        with Edgar13F(filings).serve():
            assert min(own_lists._Lists(ME, [_holding(event_date=SEP), _holding(event_date=MAR)]).filings) == MAR

    def test_the_newest_is_the_last_that_has_a_table(self):
        lost = {(ME, "infotable.xml"): 9}
        with Edgar13F([(ME, FILED[SEP], [], SEP, {}), (ME, FILED[JUN], [(*ACME, 4)], JUN, {})], lost=lost, answer=404).serve():
            assert own_lists._Lists(ME, [_holding()]).newest() is None
        with Edgar13F([a_list(SEP, (*ACME, 5)), a_list(JUN, (*ACME, 4))]).serve(), \
             patch.object(sec_13f, "fetch_13f_list", side_effect=lambda f, _: None if f["file_date"] == FILED[SEP] else {"about": {}}):
            assert own_lists._Lists(ME, [_holding()]).newest() == JUN

    @pytest.mark.parametrize("since, asked", [(MAR, ["record", "page"]), (SEP, ["record"])])
    def test_an_older_page_of_the_record_is_asked_for_where_it_reaches_so_far(self, since, asked):
        edgar = Edgar13F([a_list(q, (*ACME, 5)) for q in (SEP, JUN, MAR)], inline=1)
        with edgar.serve():
            found = sec_13f.fetch_13f_filings(ME, since=since)
        assert edgar.fetched == asked and set(found) == ({SEP, JUN, MAR} if since == MAR else {SEP})

    @pytest.mark.parametrize("what", ["record", "page"])
    def test_a_record_that_does_not_come_is_not_a_manager_without_lists(self, what):
        with Edgar13F([a_list(SEP, SOLAR), a_list(MAR, SOLAR)], inline=1, lost={(ME, what): 1}).serve(), pytest.raises(httpx.HTTPError):
            sec_13f.fetch_13f_filings(ME)

    def test_a_number_edgar_does_not_know_files_none(self):
        with Edgar13F([], lost={(ME, "record"): 1}, answer=404).serve():
            assert sec_13f.fetch_13f_filings(ME) == {}

    @pytest.mark.parametrize("cover, whole", [({}, True), ({"confidential": "false"}, True), ({"confidential": "true"}, False),
                                              ({"reportType": "13F COMBINATION REPORT"}, False)])
    def test_what_the_cover_says_of_the_list(self, cover, whole):
        listed = self._read(a_list(SEP, (*ACME, 5, "1, 2"), SOLAR, **cover, includes={1: "77", 2: "0000000078"}))
        assert listed["whole"] is whole and listed["includes"] == {1: "0000000077", 2: "0000000078"}
        assert [(r["shares"], r["managers"]) for r in listed["about"]["acme"]] == [(5, [1, 2])]
        assert listed["source_url"].endswith("0000000301-26-000000-index.htm")

    @staticmethod
    def _read(filing, issuers=None):
        edgar = Edgar13F([filing])
        with edgar.serve():
            found = sec_13f.fetch_13f_filings(filing[0])
            return sec_13f.fetch_13f_list(found[filing[3]], issuers or {"acme": ([ACME[2]], ["Acme Corporation"])})

    def test_the_rows_about_many_companies_are_those_of_each(self):
        """By the code of a number it knows, by a name, and nobody else's."""
        rows = [(*ACME, 1), ("ACME CORP", "WTS", "000360115", 2), ("ACME HLDGS CORP", "COM", "00400X103", 3), SOLAR,
                ("THE ROE GROUP INC", "COM", "77000R109", 4), ("ROE GROUP INC", "COM", "77000R109", 6)]
        about = self._read(a_list(SEP, *rows), {
            "by number": ([ACME[2]], ["Something Else Inc"]), "by name": ([], ["Acme Corp"]), "nobody": ([], ["Poe Inc"]),
            "solar": (["336433107"], []), "roe": ([], ["The Roe Group, Inc."])})["about"]
        assert {k: [r["shares"] for r in v] for k, v in about.items()} == {"by number": [1, 2], "by name": [1, 2], "solar": [5], "roe": [4, 6]}

    def test_who_else_lists_a_security_in_a_quarter(self):
        """Late corrections of other quarters are filed in the same weeks."""
        edgar = Edgar13F([*others(SEP), a_list(JUN, (*ACME, 7), cik="950"), ("951", FILED[SEP], [(*ACME, 7)], JUN), a_list(SEP, SOLAR, cik="952")])
        with edgar.serve():
            assert sec_13f.managers_listing(ACME[2], SEP) == {"0000000900", "0000000901", "0000000902"}
            assert sec_13f.managers_listing(ACME[2], JUN) == {"0000000950", "0000000951"}


@pytest.mark.parametrize("day, ends, before", [
    ("2026-01-01", "2026-03-31", "2025-12-31"), ("2026-03-31", "2026-03-31", "2025-12-31"), ("2026-04-01", "2026-06-30", "2026-03-31"),
    ("2026-09-30", "2026-09-30", "2026-06-30"), ("2026-12-31", "2026-12-31", "2026-09-30")])
def test_the_quarter_of_a_day(day, ends, before):
    assert (sec_13f.quarter_end(day), sec_13f.quarter_before(day)) == (ends, before)


class TestTheNamesOfADay:
    """`former_names.borne_on`."""
    IAC = ["IAC/INTERACTIVECORP|2020-06-30", "USA INTERACTIVE|2003-06-23", "HSN INC|"]

    @pytest.mark.parametrize("day, names", [
        ("2026-09-30", ["Match Group, Inc."]), ("2018-03-31", ["IAC/INTERACTIVECORP"]), ("2020-06-30", ["IAC/INTERACTIVECORP"]),
        ("2002-12-31", ["USA INTERACTIVE"])])
    def test_the_present_one_not_before_it_was_taken(self, day, names):
        assert former_names.borne_on(self.IAC, "Match Group, Inc.", day) == names

    def test_without_a_dated_name_the_present_one_is_of_any_day(self):
        assert former_names.borne_on(["HSN INC|"], "Acme Corp", "2001-01-01") == ["Acme Corp"]


class TestWhatACompanyIsKnownBy:
    """`own_lists._known_as`."""
    MATCH = {"issuer_name": "Match Group, Inc.", "issuer_former_names": ["IAC/INTERACTIVECORP|2020-06-30"], "issuer_other_names": ["Match"]}

    def test_by_every_number_of_its_shares(self):
        """A statement's cover may state one the company's node has not: that of the stock before a merger."""
        e = _holding(cover_cusip="000360999", issuer_cusips=["000360206", "000360305"])
        assert own_lists._known_as(e, SEP)[0] == ["000360999", ACME[2], "000360206", "000360305"]
        assert own_lists._known_as(_holding(), SEP)[0] == [ACME[2]]

    @pytest.mark.parametrize("day, names", [(SEP, ["Match Group, Inc.", "Match"]), ("2018-03-31", ["IAC/INTERACTIVECORP"])])
    def test_by_its_names_of_the_day(self, day, names):
        """On a list of 2018 "MATCH GROUP INC" is another company."""
        assert own_lists._known_as(_holding(**self.MATCH), day)[1] == names


# ── what the lists say of one holding ────────────────────────────────────────

def _holding(**kw):
    """A manager's last report: 1,000 of Acme's 20,000 shares on 31 December 2025."""
    return {"rid": "#1:1", "olabel": "Entity", "owner": "manager", "cik": "0000000301", "issuer": "acme", "issuer_name": "Acme Corp",
            "issuer_cusip": ACME[2], "issuer_sec_cik": "0000000500", "filing_type": "13G/A", "source_url": "https://www.sec.gov/last",
            "source_date": "2026-02-10", "event_date": DEC, "share_class": "Common Stock", "shares": 1000, "stake_percent": 5.0,
            "stale_reason": "final_report", **kw}


NOW = SharesOutstanding(20_000, "2026-10-31", {})


def _ask(e, *filings, total=NOW, then="not asked", cover=None, recent=JUN, judge=own_lists._ask):
    """``total``: the company's newest count; ``then``: that of the list's day, where it is asked for, or {a day: that of it
    and of every later one}; ``cover``: a foreign company's newest one with each class."""
    def share_count(cik, on=None, per_class=False):
        assert on is None or then != "not asked"
        if per_class:
            assert total.foreign
            return cover or total
        if on and isinstance(then, dict):
            return then[max(d for d in then if d <= on)]
        return then if on else total
    with Edgar13F([f for f in filings]).serve():
        return judge(e, own_lists._Lists(e["cik"], [e]), recent,
                     SimpleNamespace(share_count=share_count, managers_listing=sec_13f.managers_listing))


def _said(word):
    """(the block's day, count, percentage, whether it is a part), the end's day, or why neither."""
    b = word.block
    return (b["own_list_day"], b.get("own_list_shares"), b.get("own_list_percent"), b.get("own_list_partial")) if b else word.end[0] if word.end else word.nothing


class TestTheShareCount:
    """`own_lists._share_count`."""

    @pytest.mark.parametrize("day, asked", [((), "now 0000000500"), ((SEP,), f"{SEP} 0000000500")])
    def test_the_newest_or_that_of_a_day(self, day, asked):
        with patch.object(own_lists.sec_shares, "fetch_shares_outstanding_detail", lambda cik: SharesOutstanding(1.0, f"now {cik}", {})), \
                patch.object(own_lists.sec_shares.SharesOverTime, "at", lambda self, on: SharesOutstanding(1.0, f"{on} {self.cik}", {})):
            assert own_lists._share_count("500", *day).as_of == asked

    @pytest.mark.parametrize("day", [(), (SEP,)])
    def test_one_half_read_is_none(self, day):
        def half(*a):
            own_lists.sec_client._request_lost("https://data.sec.gov/x", None, httpx.ConnectError("down"), False)
            return NOW
        with patch.object(own_lists.sec_shares, "fetch_shares_outstanding_detail", half), \
                patch.object(own_lists.sec_shares.SharesOverTime, "at", half), pytest.raises(httpx.RequestError):
            own_lists._share_count("500", *day)

    def test_who_has_no_number_has_no_count(self):
        assert own_lists._share_count(None) is None

    @pytest.mark.parametrize("day", [(), (SEP,)])
    def test_it_is_of_the_whole_company(self, day):
        """Shares that only vote are no part of it: Ferrari's."""
        cover = SharesOutstanding(233_944_534.0, SEP, {"": 177_278_893.0, "SpecialVotingShares": 56_665_641.0}, foreign=True)
        with patch.object(own_lists.sec_shares, "fetch_shares_outstanding_detail", lambda cik: cover), \
                patch.object(own_lists.sec_shares.SharesOverTime, "at", lambda self, on: cover):
            assert own_lists._share_count("500", *day).total == 177_278_893.0


class TestWhatTheListsSay:
    def test_the_count_of_the_newest_list(self):
        word = _ask(_holding(), a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400)))
        assert word.block == {"own_list_day": SEP, "own_list_shares": 400, "own_list_percent": 2.0, "own_list_class": "COM",
                              "own_list_partial": None, "own_list_why": "final_report",
                              "own_list_url": "https://www.sec.gov/Archives/edgar/data/301/000000030126000001/0000000301-26-000001-index.htm"}
        assert word.end is None and not word.nothing

    @pytest.mark.parametrize("day", [SEP, "2026-11-30"])
    def test_a_statement_as_new_as_the_list_stands_with_its_own_figure(self, day):
        word = _ask(_holding(event_date=day, source_date="2026-12-08"), a_list(SEP, (*ACME, 400)))
        assert _said(word) == (SEP, None, None, None) and word.block["own_list_why"] == "final_report"

    def test_gone_by_the_first_list_without_it(self):
        lists = a_list(DEC, (*ACME, 1000)), a_list(MAR, (*ACME, 10)), a_list(JUN, SOLAR), a_list(SEP, SOLAR)
        word = _ask(_holding(), *lists, *others(JUN, SEP))
        assert word.end == (JUN, "https://www.sec.gov/Archives/edgar/data/301/000000030126000002/0000000301-26-000002-index.htm")

    @pytest.mark.parametrize("cover", [{"confidential": "true"}, {"reportType": "13F COMBINATION REPORT"}])
    def test_only_a_whole_list_shows_that_something_is_missing(self, cover):
        lists = a_list(DEC, (*ACME, 1000)), a_list(JUN, SOLAR, **cover), a_list(SEP, SOLAR)
        assert _said(_ask(_holding(), *lists, *others(JUN, SEP))) == SEP

    def test_not_while_nobody_else_lists_it_either(self):
        """Its shares have left the exchange, or the SEC's list of securities: nobody says whether they were sold."""
        lists = a_list(DEC, (*ACME, 1000)), a_list(SEP, SOLAR)
        assert _said(_ask(_holding(), *lists, *others(SEP, n=2))) == own_lists.NOT_PROVED
        assert _said(_ask(_holding(), *lists, *others(SEP, n=3))) == SEP

    @pytest.mark.parametrize("then, said", [(800, MAR), (790, own_lists.NOT_PROVED)])
    def test_nor_where_the_lists_had_carried_a_part_alone(self, then, said):
        """Of General Atlantic's 14.2 million of Royalty Pharma a tenth was on its list, and behind the rest stood class B."""
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, then)), a_list(MAR, SOLAR), *others(MAR))) == said
        assert _said(_ask(_holding(), a_list(DEC, SOLAR), a_list(MAR, (*ACME, then)), a_list(JUN, SOLAR), *others(JUN))) == own_lists.NOT_PROVED

    def test_a_later_list_may_have_carried_it_first(self):
        """The word of June's stands on the holding, whose own day's list was without it."""
        e = _holding(own_list_day=MAR, own_list_why="final_report", stale_reason=None)
        lists = a_list(DEC, SOLAR), a_list(MAR, (*ACME, 800)), a_list(JUN, SOLAR), *others(JUN)
        assert _said(_ask(e, *lists)) == JUN

    @pytest.mark.parametrize("foreign, said", [(False, JUN), (True, own_lists.NOT_PROVED)])
    def test_where_nothing_can_be_compared_a_foreign_one_is_not_gone(self, foreign, said):
        """No list of the statement's time: of a foreign company the lists may always have carried a part."""
        total = SharesOutstanding(20_000, "2026-03-31", {}, foreign=foreign)
        assert _said(_ask(_holding(), a_list(MAR, (*ACME, 1000)), a_list(JUN, SOLAR), *others(JUN), total=total)) == said

    def test_the_second_list_of_its_time_may_be_the_first_with_it(self):
        """About a day in February: bought since December, on March's list, and gone in June."""
        e = _holding(event_date="2026-02-17", source_date="2026-02-20")
        assert _said(_ask(e, a_list(DEC, SOLAR), a_list(MAR, (*ACME, 1000)), a_list(JUN, SOLAR), *others(JUN))) == JUN

    def test_never_on_a_list(self):
        assert _said(_ask(_holding(), a_list(DEC, SOLAR), a_list(MAR, SOLAR), a_list(SEP, SOLAR), *others(MAR, SEP))) == own_lists.NOT_PROVED

    def test_an_end_is_not_before_what_was_said(self):
        """Filed in May of a day in February: the list of March is without it, and the statement came after."""
        e = _holding(event_date="2026-02-17", source_date="2026-05-20")
        lists = a_list(DEC, (*ACME, 1000)), a_list(MAR, SOLAR), a_list(JUN, SOLAR)
        assert _said(_ask(e, *lists, *others(MAR, JUN))) == JUN

    def test_it_is_read_on_from_the_list_that_named_it_last(self):
        """The holding carries the word of June's list; that of December is not asked for again."""
        e = _holding(own_list_day=JUN, own_list_why="not_restated", stale_reason=None)
        assert _said(_ask(e, a_list(JUN, (*ACME, 9)), a_list(SEP, SOLAR), *others(SEP))) == SEP

    def test_a_manager_that_files_no_list_any_more(self):
        """What its last one names is of then; what it does not name had gone by then."""
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 1000)), a_list(MAR, (*ACME, 400)))) == own_lists.NO_LIST
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 1000)), a_list(MAR, SOLAR), *others(MAR))) == MAR
        assert _said(_ask(_holding())) == own_lists.NO_LIST

    def test_a_list_as_old_as_the_statement_that_does_not_name_it(self):
        assert _said(_ask(_holding(event_date=SEP), a_list(SEP, SOLAR), *others(SEP))) == own_lists.OF_ITS_DAY


class TestWhetherAListAnswers:
    """Only one that carried what the statement counts speaks for it."""

    @pytest.mark.parametrize("then, said", [
        (1000, (SEP, 400, 2.0, None)), (950, (SEP, 400, 2.0, None)), (940, (SEP, 400, 2.0, True)), (800, (SEP, 400, 2.0, True)),
        (790, own_lists.A_PART), (0, own_lists.A_PART)])
    def test_by_the_list_of_its_own_day(self, then, said):
        assert _said(_ask(_holding(), a_list(DEC, *([(*ACME, then)] if then else [SOLAR])), a_list(SEP, (*ACME, 400)))) == said

    def test_or_the_newest_one(self):
        """CPP Investments' shares of Netskope were on no list before it went public, and all of them on the next. What the
        list of the statement's own day left out may be left out still."""
        assert _said(_ask(_holding(), a_list(DEC, SOLAR), a_list(SEP, (*ACME, 800)))) == (SEP, 800, 4.0, True)
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 700)), a_list(SEP, (*ACME, 790)))) == own_lists.A_PART

    @pytest.mark.parametrize("before, after, said", [(1000, 0, (SEP, 400, 2.0, None)), (0, 850, (SEP, 400, 2.0, None)), (700, 700, own_lists.A_PART)])
    def test_by_one_of_the_two_around_a_day_inside_a_quarter(self, before, after, said):
        e = _holding(event_date="2026-02-17", source_date="2026-02-20")
        lists = [a_list(q, *([(*ACME, n)] if n else [SOLAR])) for q, n in ((DEC, before), (MAR, after))]
        assert _said(_ask(e, *lists, a_list(SEP, (*ACME, 400)))) == said

    @pytest.mark.parametrize("day", ["2025-12-29", "2025-12-30", DEC])
    def test_the_last_days_of_a_quarter_are_its_end(self, day):
        assert own_lists._of_its_time(_holding(event_date=day)) == [DEC]

    def test_a_day_earlier_lies_between_two(self):
        assert own_lists._of_its_time(_holding(event_date="2025-12-28")) == ["2025-09-30", DEC]

    def test_the_shares_held_count_not_the_options(self):
        lists = a_list(DEC, (*ACME, 600)), a_list(SEP, (*ACME, 400))
        assert _said(_ask(_holding(held_shares=600), *lists)) == (SEP, 400, 2.0, None)
        assert _said(_ask(_holding(), *lists)) == own_lists.A_PART

    @pytest.mark.parametrize("filed, said", [(None, (SEP, 400, 2.0, None)), (1.0, (SEP, 400, 2.0, None))])
    def test_a_company_at_home_is_taken_at_its_word_where_nothing_can_be_compared(self, filed, said):
        """No list of the statement's time, or no count in the statement."""
        assert _said(_ask(_holding(), a_list(SEP, (*ACME, 400)))) == said
        assert _said(_ask(_holding(shares=None, stake_percent=filed), a_list(DEC, (*ACME, 1)), a_list(SEP, (*ACME, 400)), then=NOW)) == said

    @pytest.mark.parametrize("filed, said", [(2.5, (SEP, 400, 2.0, None)), (2.6, own_lists.A_PART), (None, own_lists.A_PART)])
    def test_a_foreign_one_by_the_percentages(self, filed, said):
        """FMR reported 4.62 % of Infosys in 2007, and its list of today has 1.07 %: the rest is listed in India."""
        abroad = SharesOutstanding(20_000, "2026-03-31", {}, foreign=True)
        assert _said(_ask(_holding(stake_percent=filed), a_list(SEP, (*ACME, 400)), total=abroad, then=abroad)) == said


class TestWhatIsCounted:
    def test_the_same_class_is_compared_and_all_of_them_counted(self):
        """State Street on Lennar: its report is of Class A, its list names both."""
        a, b = ("ACME CORP", "CL A", "000360206"), ("ACME CORP", "CL B", "000360305")
        two = SharesOutstanding(20_000, "2026-10-31", {"A": 15_000, "B": 5_000})
        lists = a_list(DEC, (*a, 1000), (*b, 500)), a_list(SEP, (*a, 300), (*b, 100))
        word = _ask(_holding(share_class="Class A Common Stock"), *lists, total=two)
        assert _said(word) == (SEP, 400, 2.0, None) and word.block["own_list_class"] == "CL A, CL B"
        assert _said(_ask(_holding(share_class="Class B Common Stock"), *lists, total=two)) == own_lists.A_PART

    def test_preferred_stock_and_warrants_are_no_shares(self):
        pfd, wts = ("ACME CORP", "PERP PFD CNV A", "000360404"), ("ACME CORP", "*W EXP 08/03/2027", "000360115")
        lists = a_list(DEC, (*ACME, 1000)), a_list(SEP, (*pfd, 50), (*wts, 60))
        assert _said(_ask(_holding(), *lists, *others(SEP))) == SEP
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400), (*pfd, 50), (*wts, 60)))) == (SEP, 400, 2.0, None)
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 700), (*pfd, 300)), a_list(SEP, (*ACME, 400)))) == own_lists.A_PART

    def test_nor_are_receipts_on_something_of_a_company_at_home(self):
        """A thousandth of a preferred share each, or nobody says what: only a foreign company's stand for its shares."""
        dep = ("ACME CORP", "DEPOSITARY SHS", "000360503")
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400), (*dep, 90)))) == (SEP, 400, 2.0, None)
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 700), (*dep, 300)), a_list(SEP, (*ACME, 400)))) == own_lists.A_PART

    def test_a_title_without_a_letter_may_be_the_class_reported(self):
        """Most lists call Class A "COM". A common stock without a letter beside Class B is one of its own."""
        two = SharesOutstanding(20_000, "2026-10-31", {"A": 15_000, "B": 5_000})
        lists = a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400))
        assert _said(_ask(_holding(share_class="Class A Common Stock"), *lists, total=two)) == (SEP, 400, 2.0, None)
        plain = SharesOutstanding(20_000, "2026-10-31", {"": 15_000, "B": 5_000})
        assert _said(_ask(_holding(share_class="Common Stock"), *lists, total=plain)) == (SEP, 400, 2.0, None)
        assert _said(_ask(_holding(share_class="Class B Stock"), *lists, total=plain)) == own_lists.A_PART

    @pytest.mark.parametrize("then, now, said", [(3000, 3000, (SEP, 3000, 15.0, True)), (900, 1000, (SEP, 1000, 5.0, True)), (900, 990, own_lists.A_PART)])
    def test_more_of_another_class_than_the_statement_counts(self, then, now, said):
        """It holds at least those."""
        plain = SharesOutstanding(20_000, "2026-10-31", {"": 15_000, "B": 5_000})
        assert _said(_ask(_holding(share_class="Class B Stock"), a_list(DEC, (*ACME, then)), a_list(SEP, (*ACME, now)), total=plain)) == said

    @pytest.mark.parametrize("now, then, said", [
        (15_001, "not asked", (SEP, 400, 2.6665, None)), (39_999, "not asked", (SEP, 400, 1.0, None)),       # not since the statement
        (667, 20_000, own_lists.SPLIT), (667, 700, (SEP, 400, 59.97, None)),                 # one of thirty: after the list's day, or before
        (400_000, 20_000, own_lists.SPLIT), (400_000, 300_000, (SEP, 400, 0.1, None)), (400_000, None, (SEP, 400, 0.1, None))])
    def test_a_split_since_the_list_leaves_nothing_to_divide_by(self, now, then, said):
        then = SharesOutstanding(then, "2026-08-10", {}) if isinstance(then, int) else then
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400)),
                          total=SharesOutstanding(now, "2026-11-10", {}), then=then)) == said

    def test_nor_where_the_statement_has_no_count(self):
        """A row of the company's own table: nothing tells its total."""
        row, lists = _holding(shares=None, filing_type="DEF 14A"), (a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400)))
        now, then = SharesOutstanding(667, "2026-11-10", {}), SharesOutstanding(20_000, "2026-08-10", {})
        assert _said(_ask(row, *lists, total=now, then=then)) == own_lists.SPLIT

    def test_the_total_of_its_own_class_shows_that_there_was_none(self):
        """A statement is of one class. It goes by the total it states, for a small percentage is a round one, and a
        recalculated one by that it was filed with, not by the one it was divided by since."""
        two = SharesOutstanding(90_000, "2026-10-31", {"A": 21_000, "B": 69_000})
        lists = a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 900))
        assert _said(_ask(_holding(share_class="Class A Common Stock"), *lists, total=two)) == (SEP, 900, 1.0, None)
        again = _holding(stake_percent=1.1111, filed_stake_percent=5.0, shares_outstanding=90_000)
        assert _said(_ask(again, *lists, total=SharesOutstanding(90_000, "2026-10-31", {}), then=SharesOutstanding(20_000, "2026-08-10", {}))) == own_lists.SPLIT
        small = _holding(stake_percent=0.1, shares_outstanding=700_000)
        now, then = SharesOutstanding(1_500_000, "2026-10-31", {}), SharesOutstanding(700_000, "2026-08-10", {})
        assert _said(_ask(small, *lists, total=now, then=then)) == own_lists.SPLIT

    #: … older than the list of September, as in the weeks before the next report, and abroad most of the year
    COUNTED = SharesOutstanding(20_000, "2026-07-31", {})

    @pytest.mark.parametrize("june, september, said", [
        ((1000, 50_000), (10_000, 52_000), own_lists.SPLIT), ((10_000, 5_000), (900, 6_000), own_lists.SPLIT),      # ten of one, one of ten
        ((1000, 50_000), (1520, 50_000), own_lists.SPLIT), ((1000, 50_000), (1480, 50_000), (SEP, 1480, 7.4, None)),    # three of two
        ((1000, 50_000), (2400, 78_000), (SEP, 2400, 12.0, None)), ((2400, 48_000), (1000, 30_500), (SEP, 1000, 5.0, None)),      # bought, sold
        ((100, 5000), (1000, 50_000), (SEP, 1000, 5.0, None)), ((100, 1000), (1000, 50_000), (SEP, 1000, 5.0, None)),
        ((1000, 50_000), (100, 10_000), (SEP, 100, 0.5, None)), ((1000, 0), (1520, 50_000), (SEP, 1520, 7.6, None)),
        ((1000, 50_000), (1520, 0), (SEP, 1520, 7.6, None)), (None, (10_000, 52_000), (SEP, 10_000, 50.0, None))])
    def test_a_split_since_the_count_shows_on_the_managers_own_lists(self, june, september, said):
        """Many times the shares, and the position worth about the same."""
        lists = a_list(DEC, (*ACME, 1000)), a_list(JUN, *([(*ACME, june)] if june else [SOLAR])), a_list(SEP, (*ACME, september))
        assert _said(_ask(_holding(), *lists, total=self.COUNTED)) == said

    def test_by_the_last_list_up_to_the_count(self):
        """What was split before the count is in it."""
        new, old = (10_000, 50_000), (1000, 50_000)
        lists = a_list(DEC, (*ACME, old)), a_list(MAR, (*ACME, old)), a_list(JUN, (*ACME, new)), a_list(SEP, (*ACME, new))
        assert _said(_ask(_holding(), *lists, total=self.COUNTED)) == (SEP, 10_000, 50.0, None)
        assert _said(_ask(_holding(), *lists, total=SharesOutstanding(20_000, "2026-05-10", {}))) == own_lists.SPLIT
        assert _said(_ask(_holding(), *lists, total=SharesOutstanding(20_000, SEP, {}))) == (SEP, 10_000, 50.0, None)        # of the list's day

    @pytest.mark.parametrize("day, its_total, said", [
        ("2026-08-31", 200_000, own_lists.SPLIT), ("2026-08-31", 21_000, (SEP, 400, 2.0, None)), ("2026-07-31", 200_000, (SEP, 400, 2.0, None)),
        ("2026-08-31", None, (SEP, 400, 2.0, None))])
    def test_a_statement_about_a_day_after_the_count_shows_it_too(self, day, its_total, said):
        e = _holding(event_date=day, source_date="2026-09-04", shares_outstanding=its_total, **({} if its_total else {"shares": None}))
        assert _said(_ask(e, a_list(JUN, (*ACME, 1000)), a_list(SEP, (*ACME, 400)), total=self.COUNTED)) == said

    TEN = SharesOutstanding(200_000, "2026-03-31", {}, foreign=True, ads_ratios=(("2010-01-01", 10.0, ""),))

    def test_one_that_counts_receipts_shows_none(self):
        """1,000 receipts of 20,000, where the company counts 200,000 shares."""
        ads, later = ("ACME CORP", "SPONSORED ADS", "892331307"), {"event_date": "2026-05-31", "source_date": "2026-06-05"}
        lists = a_list(MAR, (*ads, 1000)), a_list(JUN, (*ads, 1000)), a_list(SEP, (*ads, 400))
        assert _said(_ask(_holding(issuer_cusip="892331307", **later), *lists, total=self.TEN)) == (SEP, 400, 2.0, None)
        assert _said(_ask(_holding(issuer_cusip="892331307", shares_outstanding=2000, **later), *lists, total=self.TEN)) == own_lists.SPLIT

    @pytest.mark.parametrize("title", ["SPONSORED ADS", "COM"])
    @pytest.mark.parametrize("shares, outstanding", [(1000, 20_000), (10_000, 200_000)])        # the report counts receipts, or shares
    def test_receipts_are_told_by_their_number_and_counted_as_such(self, title, shares, outstanding):
        """Of Toyota's ADS, ten shares each, one list says "COM"."""
        ads = ("ACME CORP", title, "892331307")
        e = _holding(issuer_cusip="892331307", shares=shares, shares_outstanding=outstanding, share_class="Common Stock")
        word = _ask(e, a_list(DEC, (*ads, 1000)), a_list(SEP, (*ads, 400)), total=self.TEN, then=self.TEN)
        assert _said(word) == (SEP, 400, 2.0, None)

    @pytest.mark.parametrize("shares, outstanding", [(1000, 20_000), (10_000, 200_000)])
    def test_a_tenth_of_the_receipts_is_a_part(self, shares, outstanding):
        ads = ("ACME CORP", "SPONSORED ADS", "892331307")
        e = _holding(issuer_cusip="892331307", shares=shares, shares_outstanding=outstanding, share_class="Common Stock")
        assert _said(_ask(e, a_list(DEC, (*ads, 100)), a_list(SEP, (*ads, 400)), total=self.TEN, then=self.TEN)) == own_lists.A_PART

    def test_the_share_listed_abroad_is_none(self):
        own = ("ACME CORP", "COM", "J92676113")
        e = _holding(issuer_cusip="J92676113", shares=10_000, shares_outstanding=200_000)
        assert _said(_ask(e, a_list(DEC, (*own, 10_000)), a_list(SEP, (*own, 4000)), total=self.TEN)) == (SEP, 4000, 2.0, None)

    @pytest.mark.parametrize("number, said", [("G9470A102", (SEP, 400, 2.0, None)), ("40049J206", own_lists.NO_TOTAL)])
    def test_the_count_of_a_foreign_cover_divides_the_share_itself(self, number, said):
        """VTEX lists its class A, under a number from abroad; Televisa a bundle of 585 shares, which the title does not tell."""
        cover = SharesOutstanding(20_000, "2026-03-31", {"A": 12_000, "B": 8_000}, foreign=True, underlying=True)
        row, e = ("ACME CORP", "SHS CL A", number), _holding(issuer_cusip=number, share_class="Class A Common Shares")
        assert _said(_ask(e, a_list(DEC, (*row, 1000)), a_list(SEP, (*row, 400)), total=cover)) == said

    @pytest.mark.parametrize("total", [None, SharesOutstanding(300, "2026-10-31", {}), SharesOutstanding(20_000, "2026-10-31", {"A": 1, "B": 2}, unequal=True)])
    def test_without_a_total_to_divide_by_it_stays_an_earlier_report(self, total):
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400)), total=total)) == own_lists.NO_TOTAL

    def test_a_tiny_rest_has_a_count_and_no_percentage(self):
        huge = SharesOutstanding(9e9, "2026-10-31", {})
        assert _said(_ask(_holding(), a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 1)), total=huge, then=huge)) == (SEP, 1, None, None)


# ── a statement in force, and a list of a later day ──────────────────────────

def _newer(e, *filings, **kw):
    """What the lists say beside a statement in force."""
    return _ask(e, *filings, judge=own_lists._newer, **kw)


def _in_force(**kw):
    """1,000 of Acme's 20,000 shares on 31 March 2026."""
    return _holding(**{"event_date": MAR, "source_date": "2026-05-10", "stale_reason": None, **kw})


class TestAStatementInForce:
    """Findings item 493: nothing is missing without the list, so it speaks only where the two count alike."""

    def test_the_count_of_a_later_list(self):
        word = _newer(_in_force(), a_list(MAR, (*ACME, 1000)), a_list(JUN, (*ACME, 700)), a_list(SEP, (*ACME, 400)))
        assert word == (word.block, None, "") and word.block == {
            "own_list_day": SEP, "own_list_shares": 400, "own_list_percent": 2.0, "own_list_class": "COM",
            "own_list_url": "https://www.sec.gov/Archives/edgar/data/301/000000030126000002/0000000301-26-000002-index.htm"}

    @pytest.mark.parametrize("day", [SEP, "2026-10-15"])
    def test_a_statement_as_new_as_the_list_is_not_asked_about(self, day):
        assert _newer(_in_force(event_date=day, source_date="2026-11-10"), a_list(SEP, (*ACME, 400))) == own_lists._Word()

    def test_nor_by_a_list_of_no_quarter_that_counts_for_today(self):
        lists = a_list(DEC, (*ACME, 1000)), a_list(MAR, (*ACME, 400))
        e = _in_force(event_date=DEC)
        assert _newer(e, *lists) == _newer(e) == own_lists._Word() and _newer(e, *lists, recent=MAR).block["own_list_shares"] == 400

    @pytest.mark.parametrize("then, alike", [(1000, True), (950, True), (1052, True), (940, False), (1060, False), (0, False)])
    def test_the_list_of_its_own_day_has_what_it_counts(self, then, alike):
        """No less, and no more: 1,060 may be those of a manager that reports apart."""
        lists = a_list(MAR, *([(*ACME, then)] if then else [SOLAR])), a_list(SEP, (*ACME, 400))
        assert _said(_newer(_in_force(), *lists)) == ((SEP, 400, 2.0, None) if alike else own_lists.NOT_ALIKE)

    def test_a_later_one_that_has_it_shows_nothing(self):
        """Who reported options has shares of them since, or has bought as many: nobody knows."""
        assert _said(_newer(_in_force(), a_list(MAR, (*ACME, 700)), a_list(SEP, (*ACME, 1000)))) == own_lists.NOT_ALIKE
        assert _said(_newer(_in_force(), a_list(SEP, (*ACME, 1000)))) == own_lists.NOT_ALIKE

    @pytest.mark.parametrize("before, after, alike", [(1000, 300, True), (300, 1000, True), (980, 1030, True), (900, 1100, False)])
    def test_one_of_the_two_around_a_day_inside_a_quarter(self, before, after, alike):
        e = _in_force(event_date="2026-02-17", source_date="2026-02-20")
        word = _newer(e, a_list(DEC, (*ACME, before)), a_list(MAR, (*ACME, after)), a_list(SEP, (*ACME, 400)))
        assert _said(word) == ((SEP, 400, 2.0, None) if alike else own_lists.NOT_ALIKE)

    def test_the_shares_held_are_compared_and_a_row_of_a_table_has_none(self):
        lists = a_list(MAR, (*ACME, 600)), a_list(SEP, (*ACME, 400))
        assert _said(_newer(_in_force(held_shares=600), *lists)) == (SEP, 400, 2.0, None)
        assert _said(_newer(_in_force(shares=None, filing_type="DEF 14A"), *lists)) == own_lists.NOT_ALIKE

    def test_gone_by_the_first_list_without_it(self):
        """Who falls from 4.9 % to nothing has to say so by no amendment."""
        lists = a_list(MAR, (*ACME, 1000)), a_list(JUN, SOLAR), a_list(SEP, SOLAR)
        assert _said(_newer(_in_force(), *lists, *others(JUN, SEP))) == JUN
        assert _said(_newer(_in_force(), *lists, *others(JUN, SEP, n=2))) == own_lists.NOT_PROVED
        assert _said(_newer(_in_force(), lists[0], a_list(SEP, SOLAR, confidential="true"), *others(SEP))) == own_lists.NOT_PROVED

    def test_shares_an_included_manager_states_itself(self):
        """Nobody knows then what the statement was about, so it stands."""
        lists = a_list(MAR, (*ACME, 1000)), a_list(SEP, (*ACME, 400), (*ACME, 100, "2"), includes={2: "77"})
        with patch.object(own_lists, "_without_anothers", lambda e, listed, rows: [r for r in rows if not r.get("managers")]):
            assert _said(_newer(_in_force(), *lists)) == own_lists.ANOTHERS
        with patch.object(own_lists, "_without_anothers", lambda e, listed, rows: rows):
            assert _said(_newer(_in_force(), *lists)) == (SEP, 500, 2.5, None)

    def test_no_figure_without_a_total_or_across_a_split(self):
        lists = a_list(MAR, (*ACME, 1000)), a_list(SEP, (*ACME, 400))
        assert _said(_newer(_in_force(), *lists, total=SharesOutstanding(300, "2026-10-31", {}))) == own_lists.NO_TOTAL
        now, then = SharesOutstanding(2_000, "2026-10-31", {}), SharesOutstanding(20_000, SEP, {})
        assert _said(_newer(_in_force(), *lists, total=now, then=then)) == own_lists.SPLIT


def _of(total, day="2026-10-31", **by_class):
    return SharesOutstanding(total, day, {k.strip("_"): n for k, n in by_class.items()})


class TestTheTotalOfAStatementInForce:
    """Its percentage and the list's stand beside each other, so both have to be of the same shares
    (`own_lists._same_total`). Here the holder had 1,000 of 20,202 in March, and has 400."""
    LISTS = a_list(MAR, (*ACME, 1000)), a_list(SEP, (*ACME, 400))

    def _word(self, then="not asked", total=NOW, cover=None, **kw):
        return _said(_newer(_in_force(**{"stake_percent": 4.95, **kw}), *self.LISTS, total=total, then=then, cover=cover))

    @pytest.mark.parametrize("now, percent", [(20_000, 2.0), (22_000, 1.8182), (18_500, 2.1622)])
    def test_as_good_as_the_same_total(self, now, percent):
        assert self._word(total=_of(now)) == (SEP, 400, percent, None)

    @pytest.mark.parametrize("now, percent", [(66_000, 0.6061), (30_000, 1.3333), (16_000, 2.5)])
    def test_shares_issued_or_bought_back_since(self, now, percent):
        """By the company's own counts then: the newest before its day, before its filing, or the one after."""
        for then in ({"2025-01-01": _of(20_100), "2026-05-15": _of(now)}, {"2025-01-01": _of(200_000), "2026-05-01": _of(20_100), "2026-05-15": _of(now)},
                     {"2025-01-01": _of(200_000), "2026-08-01": _of(20_100), SEP: _of(now)}):
            assert self._word(then, _of(now)) == (SEP, 400, percent, None), then

    def test_a_count_with_shares_in_it_that_no_holder_counts(self):
        """PG&E's has the quarter in it that its own subsidiary holds."""
        assert self._word(_of(24_900), _of(25_000)) == own_lists.OTHER_TOTAL

    def test_a_company_that_says_nothing_of_that_time(self):
        assert self._word({"2025-01-01": None, SEP: _of(25_000)}, _of(25_000)) == own_lists.OTHER_TOTAL

    def test_the_total_of_then_is_what_it_was_divided_by_as_filed(self):
        """Divided again by 20,202 shares; 12,500 were counted when it was filed."""
        then = {"2025-01-01": _of(12_500), SEP: _of(25_000)}
        assert self._word(then, _of(25_000), filed_stake_percent=8.0, shares_outstanding=20_202) == (SEP, 400, 1.6, None)
        assert self._word(then, _of(25_000)) == own_lists.OTHER_TOTAL

    @pytest.mark.parametrize("day, now, percent", [(SEP, 25_000, None), (SEP, 20_900, None), (SEP, 20_500, 1.9512), ("2026-11-23", 20_900, 1.9139)])
    def test_a_count_older_than_the_statements_total_has_to_be_it(self, day, now, percent):
        """Wix has a fifth fewer shares than its last annual report says, and who reported since knows it."""
        said = self._word({"2025-01-01": _of(now, day)}, _of(now, day), denominator_date="2026-11-23")
        assert said == ((SEP, 400, percent, None) if percent else own_lists.OTHER_TOTAL)

    def test_it_is_the_statements_own_day_where_nobody_divided_it_again(self):
        lists = a_list(MAR, (*ACME, 1000)), a_list(JUN, (*ACME, 1000)), a_list(SEP, (*ACME, 400))
        for day, said in (("2026-08-14", own_lists.OTHER_TOTAL), ("2026-08-16", (SEP, 400, 1.9139, None))):
            e = _in_force(stake_percent=4.95, event_date="2026-08-15", source_date="2026-08-20", shares=1000)
            assert _said(_newer(e, *lists, a_list(SEP, (*ACME, 400)), total=_of(20_900, day))) == said, day

    def test_a_statement_about_one_of_several_classes(self):
        """Its total is that of the class, and the list's is that of them all; no count of then is asked for."""
        assert self._word(total=_of(30_000, A=20_200, B=9_800), share_class="Class A Common Stock") == (SEP, 400, 1.3333, None)
        then = {"2025-01-01": _of(30_000, A=20_200, B=9_800), SEP: _of(45_000, A=30_000, B=15_000)}
        assert self._word(then, then[SEP], share_class="Class A Common Stock") == (SEP, 400, 0.8889, None)

    @pytest.mark.parametrize("title", ["Common Stock", "COM", "REIT", None])
    def test_a_statement_that_does_not_name_the_class(self, title):
        """Vanguard's "Common Stock" at Tradeweb are 5.4 % of its Class A, and 2.7 % of all."""
        then = {"2025-01-01": _of(30_000, B=9_800, A=20_200), SEP: _of(45_000, A=30_000, B=15_000)}
        assert self._word(total=_of(30_000, A=20_200, B=9_800), share_class=title) == (SEP, 400, 1.3333, None)
        assert self._word(then, then[SEP], share_class=title) == (SEP, 400, 0.8889, None)
        assert self._word(then[SEP], then[SEP], share_class=title) == own_lists.OTHER_TOTAL      # … nor is any as large, now or then

    def test_a_foreign_company_whose_cover_alone_tells_the_classes(self):
        """Copa's Class A are 30.2 of its 41.1 million shares, and EDGAR gives the sum."""
        total, cover = SharesOutstanding(30_000, DEC, {}, foreign=True), SharesOutstanding(30_000, DEC, {"A": 20_200, "B": 9_800}, foreign=True)
        for title in ("Class A Common Stock", "Common Stock"):
            assert self._word(total=total, cover=cover, share_class=title) == (SEP, 400, 1.3333, None), title
        assert self._word(None, total, cover, share_class="Class B Common Stock") == own_lists.OTHER_TOTAL
        without = SharesOutstanding(30_000, DEC, {"": 20_200, "B": 9_800}, foreign=True)
        assert self._word(total=total, cover=without) == (SEP, 400, 1.3333, None)

    def test_a_foreign_company_that_has_issued_shares(self):
        """Afya had 47.9 million Class A shares at the end of 2023, and has 59.0."""
        def count(day, a, b):
            return SharesOutstanding(a + b, day, {"A": a, "B": b}, foreign=True)
        then = {"2025-01-01": count("2025-12-31", 20_200, 9_800), SEP: count(JUN, 26_000, 14_000)}
        assert self._word(then, then[SEP], share_class="CLASS A COMMON STOCK") == (SEP, 400, 1.0, None)
        assert self._word(then, then[SEP], share_class="CLASS B COMMON STOCK") == own_lists.OTHER_TOTAL

    def test_what_the_holder_calls_the_shares_says_nothing(self):
        then = {"2025-01-01": _of(20_100), SEP: _of(16_000)}
        for title in ("REIT", "Ordinary Shares", None):
            assert self._word(then, _of(16_000), share_class=title) == (SEP, 400, 2.5, None), title

    def test_a_class_the_newest_cover_has_under_another_name(self):
        """Sunoco LP's common units, `sun:SUNMember` since November 2026: they are missing from the total."""
        then = _of(27_000, _=20_200, C=1_800, D=5_000)
        assert self._word(then, _of(6_800, SUN=20_200, C=1_800, D=5_000)) == own_lists.OTHER_TOTAL

    def test_depositary_receipts(self):
        """Ten shares each: the statement counts 10,000 of 202,020 shares, the list 400 receipts."""
        total = SharesOutstanding(200_000, "2026-10-31", {}, foreign=True, ads_ratios=(("2020-01-01", 10.0, "ADS"),))
        lists = a_list(MAR, ("ACME CORP", "SPONSORED ADS", ACME[2], 1000)), a_list(SEP, ("ACME CORP", "SPONSORED ADS", ACME[2], 400))
        for shares in (10_000, 1_000):                 # … or the receipts
            assert _said(_newer(_in_force(stake_percent=4.95, shares=shares), *lists, total=total)) == (SEP, 400, 2.0, None), shares

    def test_a_statement_without_a_percentage(self):
        """Cannae's on Alight gives the total alone, and there is one share of twenty now."""
        assert self._word(stake_percent=None, shares_outstanding=20_202) == (SEP, 400, 2.0, None)
        then = {"2025-01-01": _of(29_800), SEP: _of(20_000)}
        assert self._word(then, stake_percent=None, shares_outstanding=30_000) == (SEP, 400, 2.0, None)
        assert self._word(NOW, stake_percent=None, shares_outstanding=30_000) == own_lists.OTHER_TOTAL
        assert self._word(NOW, stake_percent=None) == (SEP, 400, 2.0, None)          # … or none


# ── what a statement counts that is not issued yet ───────────────────────────

def _with_warrants(**kw):
    """A statement in force: 1,000 of Acme's 20,000 shares on 31 August 2026, its warrants among them."""
    return _holding(**{"event_date": "2026-08-31", "source_date": "2026-09-08", "stale_reason": None, "counts_unissued": True, **kw})


def _issued(e, *filings, total=NOW, then="not asked", recent=JUN):
    def share_count(cik, on=None):
        assert on is None or then != "not asked"
        return then if on else total
    with Edgar13F([*filings]).serve():
        return own_lists._issued(e, own_lists._Lists(e["cik"], [e]), recent,
                                 SimpleNamespace(share_count=share_count, managers_listing=sec_13f.managers_listing))


class TestWhatIsIssued:
    """Findings item 252: a 13D/G counts the shares its holder may still receive."""

    def test_how_many_shares_the_newest_list_has(self):
        held = _issued(_with_warrants(), a_list(SEP, (*ACME, 600), (*ACME, 50), SOLAR))
        assert held == {"held_shares": 650, "held_percent": 3.25, "held_day": SEP, "filed_held_shares": None,
                        "held_url": "https://www.sec.gov/Archives/edgar/data/301/000000030126000000/0000000301-26-000000-index.htm"}

    def test_only_of_a_statement_that_may_count_others_and_does_not_say_how_many(self):
        lists = a_list(SEP, (*ACME, 600))
        assert _issued(_with_warrants(counts_unissued=None), lists) is None and _issued(_with_warrants(stake_percent=None), lists) is None
        assert _issued(_with_warrants(held_shares=700, held_percent=3.5), lists) is None and _issued(_with_warrants(held_shares=0), lists) is None
        assert _issued(_with_warrants(held_shares=700, held_percent=3.5, held_day=JUN), lists)["held_shares"] == 600       # a list of before

    @pytest.mark.parametrize("june, september, said", [
        (700, 600, 600), (700, 900, 900), (670, 600, 600), (660, 600, None),       # the two have to count alike in June
        (700, 1000, 1000), (700, 1200, 1000),                                      # all it reported is issued by now
        (None, 600, None), (None, 700, 700)])
    def test_a_later_list_comes_before_what_the_statement_says_itself(self, june, september, said):
        """Findings item 491. Redmile told 4,073,787 issued shares of Nurix apart in June, and lists 7,901,085 in September."""
        e = _with_warrants(held_shares=700, held_percent=3.5)
        lists = [a_list(JUN, (*ACME, june) if june else SOLAR), a_list(SEP, (*ACME, september))]
        held = _issued(e, *lists)
        assert (held and (held["held_shares"], held["held_percent"], held["held_day"], held["filed_held_shares"])) == (said and (said, said / 200, SEP, 700))
        if held:
            assert _issued({**e, **held}, *lists) == held                          # asked again it says the same
            assert _issued({**e, **held, "filed_held_shares": 500}, *lists) is None

    @pytest.mark.parametrize("day, said", [("2026-09-25", 660), ("2026-09-28", None), ("2026-09-30", None)])
    def test_and_not_before_a_statement_of_its_own_day(self, day, said):
        held = _issued(_with_warrants(held_shares=650, held_percent=3.25, event_date=day, source_date="2026-10-08"), a_list(SEP, (*ACME, 660)))
        assert (held and held["held_shares"]) == said

    @pytest.mark.parametrize("june, said", [(SOLAR, 600), ((*ACME, 100), None)])
    def test_where_none_of_them_was_issued(self, june, said):
        held = _issued(_with_warrants(held_shares=0), a_list(JUN, june), a_list(SEP, (*ACME, 600)))
        assert (held and (held["held_shares"], held["filed_held_shares"])) == (said and (said, 0))

    def test_that_a_later_list_has_none_of_them_left(self):
        """Velan's on Jasper: 2,649,195 shares in August, and none on the list of September."""
        e, june = _with_warrants(held_shares=700, held_percent=3.5), a_list(JUN, (*ACME, 700))
        assert _issued(e, june, a_list(SEP, SOLAR), *others(SEP))["held_shares"] == 0
        assert _issued(e, june, a_list(SEP, SOLAR), *others(SEP, n=2)) is None

    @pytest.mark.parametrize("day, quarter, recent, said", [
        ("2026-09-30", SEP, JUN, 600), ("2026-10-01", SEP, JUN, None), ("2026-03-15", MAR, MAR, 600), ("2026-03-15", MAR, JUN, None)])
    def test_by_a_list_as_new_as_the_statement_and_of_today(self, day, quarter, recent, said):
        held = _issued(_with_warrants(event_date=day, source_date=day), a_list(quarter, (*ACME, 600)), recent=recent)
        assert (held and held["held_shares"]) == said

    def test_by_the_day_it_was_filed_where_it_names_none(self):
        assert _issued(_with_warrants(event_date=None, source_date="2026-10-05"), a_list(SEP, (*ACME, 600))) is None

    @pytest.mark.parametrize("cover", [{"confidential": "true"}, {"reportType": "13F COMBINATION REPORT"}])
    def test_a_list_of_a_part_says_nothing(self, cover):
        assert _issued(_with_warrants(), a_list(SEP, (*ACME, 600), **cover)) is None

    @pytest.mark.parametrize("total", [
        None, SharesOutstanding(20_000, "2026-10-31", {}, foreign=True), SharesOutstanding(20_000, "2026-10-31", {"A": 15_000, "B": 5_000})])
    def test_nor_any_about_a_company_from_abroad_or_with_two_classes(self, total):
        assert _issued(_with_warrants(), a_list(SEP, (*ACME, 600)), total=total) is None

    @pytest.mark.parametrize("witnesses, said", [(3, (0, 0.0)), (2, None)])
    def test_none_of_its_shares_on_a_list_that_would_name_them(self, witnesses, said):
        held = _issued(_with_warrants(cover_cusip="000360999"), a_list(SEP, SOLAR), *others(SEP, n=witnesses))
        assert (held and (held["held_shares"], held["held_percent"])) == said
        assert held is None or held["held_url"].endswith("0000000301-26-000000-index.htm")

    def test_the_manager_itself_is_no_witness(self):
        """Its own warrants are on the list under the company's number, and are no shares."""
        warrants = a_list(SEP, ("ACME CORP", "WTS", ACME[2], 600))
        assert _issued(_with_warrants(), warrants, *others(SEP, n=2)) is None
        assert _issued(_with_warrants(), warrants, *others(SEP, n=3))["held_shares"] == 0

    @pytest.mark.parametrize("shares, total, said", [(1000, 20_000, None), (1200, 20_000, None), (999, 20_000, None), (998, 20_000, 998),
                                                     (1000, 20_010, None), (1000, 21_000, 1000)])
    def test_nothing_where_the_holder_has_no_less_than_it_reported(self, shares, total, said):
        """By the percentages as they are shown: 4.998 % is 5.0, and a total that grew makes the same count a smaller part."""
        e = _with_warrants(stake_percent=4.995 if total == 20_000 else 5.0)
        held = _issued(e, a_list(SEP, (*ACME, shares)), total=SharesOutstanding(total, "2026-10-31", {}))
        assert (held and held["held_shares"]) == said

    def test_a_split_since_the_list_leaves_nothing_to_divide_by(self):
        e, lists, now = _with_warrants(shares_outstanding=200_000, shares=10_000), a_list(SEP, (*ACME, 600)), SharesOutstanding(20_000, "2026-10-31", {})
        assert _issued(e, lists, total=now, then=SharesOutstanding(200_000, SEP, {})) is None
        assert _issued(e, lists, total=now, then=SharesOutstanding(20_500, SEP, {}))["held_percent"] == 3.0
        none = a_list(SEP, SOLAR), *others(SEP)
        assert _issued(e, *none, total=now, then=SharesOutstanding(200_000, SEP, {}))["held_shares"] == 0                     # nothing is nothing

    def test_nor_does_one_since_the_count(self):
        """The cover is of July, and the manager's list of June has ten times the shares, worth the same."""
        e, july = _with_warrants(event_date=JUN, source_date="2026-07-08"), SharesOutstanding(20_000, "2026-07-31", {})
        now = a_list(SEP, (*ACME, (60, 3000)))
        assert _issued(e, a_list(JUN, (*ACME, (600, 3000))), now, total=july) is None
        assert _issued(e, a_list(JUN, (*ACME, (60, 3000))), now, total=july)["held_shares"] == 60

    def test_what_an_included_manager_states_itself_is_that_managers(self):
        lists = a_list(SEP, (*ACME, 600), (*ACME, 100, "2"), includes={2: "77"})
        with patch.object(own_lists, "_without_anothers", lambda e, listed, rows: [r for r in rows if not r.get("managers")]):
            assert _issued(_with_warrants(), lists)["held_shares"] == 600
        with patch.object(own_lists, "_without_anothers", lambda *a: []):
            assert _issued(_with_warrants(), lists) is None


def test_a_lists_word_about_the_issued_shares_is_not_the_statements():
    """Else what the step says would hang on what it had said the quarter before."""
    assert [own_lists._said(_holding(**kw)) for kw in (
        {}, {"held_shares": 700}, {"held_shares": 0}, {"held_shares": 700, "held_day": SEP},
        {"held_shares": 700, "held_day": SEP, "filed_held_shares": 800})] == [1000, 700, 1000, 1000, 800]


# ── the other class of a company that has two ────────────────────────────────

#: Zillow's shape: a Class A with votes, a Class C without, and the founders' Class B, which nobody can buy
CLASSES = {"A": 10_000.0, "B": 2_000.0, "C": 30_000.0}
TITLES = {"A": "Class A Common Stock, $0.0001 par value", "C": "Class C Capital Stock, $0.0001 par value"}
TWO = own_lists._Company(SharesOutstanding(42_000, "2026-10-31", CLASSES, listed=tuple(TITLES.items())), TITLES, {ACME[2]: "A"})
CL_A, CL_C = ("ACME CORP", "CL A", ACME[2]), ("ACME CORP", "CL C CAP STK", "000360305")
COM_A, COM_C = ("ACME CORP", "COM", ACME[2]), ("ACME CORP", "COM", "000360305")
THIRD = "000360404"
HERE = "https://www.sec.gov/Archives/edgar/data/301/000000030126000000/0000000301-26-000000-index.htm"


def _usd(*row, at=50):
    """A row of a list with its shares valued at ``at`` dollars each."""
    *what, shares = row
    return (*what, (shares, shares * at))


def _of_a(**kw):
    """A statement in force: 1,000 of Acme's 10,000 Class A shares on 30 September 2026."""
    return _holding(**{"share_class": "Class A Common Stock", "event_date": SEP, "source_date": "2026-11-10", "shares_outstanding": 10_000,
                       "stake_percent": 10.0, "stale_reason": None, **kw})


def _told(e, *filings, company=TWO, then="not asked", recent=JUN):
    def share_count(cik, on=None):
        assert then != "not asked"
        return then
    with Edgar13F([*filings]).serve():
        return own_lists._told(e, own_lists._Lists(e["cik"], [e]), recent, company, SimpleNamespace(share_count=share_count))


def _rows_of(told):
    """[(a class's letter, shares, percent, whether it is a part)], "own" for the statement's."""
    return told and [(own_lists.class_letter(r["class"]), *(("own",) if r.get("own") else (r["shares"], r["percent"], r.get("partial")))) for r in told]


class TestTheOtherClass:
    """Findings item 474: what a statement in force leaves out."""

    def test_what_the_newest_list_has_of_it(self):
        assert _told(_of_a(), a_list(SEP, _usd(*CL_A, 1000), _usd(*CL_C, 3000))) == [
            {"class": TITLES["C"], "shares": 3000, "percent": 10.0, "day": SEP, "url": HERE}]

    def test_that_it_has_none_is_an_answer(self):
        assert _rows_of(_told(_of_a(), a_list(SEP, _usd(*CL_A, 1000)))) == [("C", 0, 0.0, None)]

    def test_a_statement_about_both_leaves_nothing_out(self):
        assert _told(_of_a(share_class="Class A and Class C Common Stock", shares=4000), a_list(SEP, _usd(*CL_A, 1000), _usd(*CL_C, 3000))) == []

    @pytest.mark.parametrize("rows, said", [
        ([(*COM_A, 1000), (*COM_C, 3000)], [("C", 3000, 10.0, None)]),                        # "COM" for both: one number is known
        ([(*CL_A, 1000), ("ACME CORP", "COM", "000360305", 3000)], [("C", 3000, 10.0, None)]),
        ([(*COM_A, 1000), (*COM_C, 3000), ("ACME CORP", "COM", THIRD, 5)], None),             # two that nobody knows
        ([(*CL_A, 600), ("ACME CORP", "CL A", THIRD, 400), (*CL_C, 3000)], [("C", 3000, 10.0, None)]),       # one class, two numbers
        ([(*CL_A, 1000), ("ACME CORP", "CL C", "000360115", 9), ("ACME CORP", "PFD SER A", THIRD, 7), (*CL_C, 3000)], [("C", 3009, 10.03, None)]),
        ([("ACME CORP", "CL A", THIRD, 1000), ("ACME CORP", "CL C", ACME[2], 3000)], [("C", 3000, 10.0, None)]),     # the title goes first
        ([(*CL_A, 1000), ("ACME CORP", "CL D", "000360305", 3000)], [("C", 3000, 10.0, None)]),       # no class of the company's: the one left
        ([("ACME CORP", "COM", THIRD, 3000)], None),                                                  # and two are left
    ])
    def test_by_its_title_else_by_its_number(self, rows, said):
        assert _rows_of(_told(_of_a(), a_list(SEP, *(_usd(*r) for r in rows)))) == said

    def test_which_class_the_statement_is_about(self):
        """Vanguard writes "Common Stock" of Alphabet's Class A, and the other statements know the number."""
        lists = a_list(SEP, _usd(*CL_A, 1000), _usd(*CL_C, 3000))
        untitled = _of_a(share_class="Common Stock", cover_cusip=ACME[2])
        assert _rows_of(_told(untitled, lists)) == [("A", "own"), ("C", 3000, 10.0, None)]
        assert _rows_of(_told(untitled, lists, company=TWO._replace(numbers={}))) == [("A", "own"), ("C", 3000, 10.0, None)]   # … or the list
        assert _rows_of(_told(_of_a(share_class="Common Stock", cover_cusip="000360305", shares=3000), lists)) == [("C", "own"), ("A", 1000, 10.0, None)]
        for number in (None, "77000R109"):
            assert _told(_of_a(share_class="Common Stock", cover_cusip=number), lists) is None

    def test_the_common_shares_without_a_letter_need_no_word(self):
        classes, titles = {"": 10_000.0, "B": 30_000.0}, {"": "Common Stock", "B": "Class B Common Stock"}
        two = own_lists._Company(SharesOutstanding(40_000, "2026-10-31", classes), titles, {})
        lists = a_list(SEP, _usd("ACME CORP", "COMMON STOCK", ACME[2], 1000), _usd("ACME CORP", "CL B", "000360305", 3000))
        assert _rows_of(_told(_of_a(share_class="Common Stock"), lists, company=two)) == [("B", 3000, 10.0, None)]

    @pytest.mark.parametrize("of_a, said", [(1000, None), (950, None), (940, True), (800, True), (790, "nothing"), (0, "nothing")])
    def test_a_list_that_has_little_of_the_one_it_reports_says_nothing_of_the_other(self, of_a, said):
        """Zazove reports 752,693 shares of Urban One with its convertible notes, and lists 15,202."""
        told = _told(_of_a(), a_list(SEP, *([_usd(*CL_A, of_a)] if of_a else []), _usd(*CL_C, 3000)))
        assert (told[0].get("partial") if told else "nothing") == said

    def test_the_list_of_its_own_day_may_have_had_it(self):
        """Since sold, and the newest list has less: what it names of the other class is of today."""
        e = _of_a(event_date=MAR, source_date="2026-05-10")
        assert _rows_of(_told(e, a_list(MAR, _usd(*CL_A, 1000)), a_list(SEP, _usd(*CL_A, 100), _usd(*CL_C, 3000)))) == [("C", 3000, 10.0, None)]
        assert _told(e, a_list(MAR, _usd(*CL_A, 500)), a_list(SEP, _usd(*CL_A, 100), _usd(*CL_C, 3000))) is None
        now = a_list(SEP, _usd(*CL_A, 1000), _usd(*CL_C, 3000))               # or the newest one has it
        assert _rows_of(_told(e, a_list(MAR, _usd(*CL_A, 500)), now)) == [("C", 3000, 10.0, True)]
        assert _rows_of(_told(e, now)) == [("C", 3000, 10.0, None)]           # no list of its time: nothing says that they leave something out
        between = _of_a(event_date="2026-02-17", source_date="2026-02-20")
        assert _rows_of(_told(between, a_list(DEC, _usd(*CL_A, 850)), a_list(MAR, SOLAR), a_list(SEP, _usd(*CL_C, 3000)))) == [("C", 3000, 10.0, None)]

    def test_the_shares_held_are_compared_and_a_row_of_the_table_has_none(self):
        lists = a_list(SEP, _usd(*CL_A, 600), _usd(*CL_C, 3000))
        assert _told(_of_a(), lists) is None and _rows_of(_told(_of_a(held_shares=600), lists)) == [("C", 3000, 10.0, None)]
        assert _rows_of(_told(_of_a(shares=None, filing_type="DEF 14A"), lists)) == [("C", 3000, 10.0, None)]

    def test_no_list_of_today(self):
        assert _told(_of_a(event_date=MAR), a_list(MAR, _usd(*CL_A, 1000), _usd(*CL_C, 3000))) is None
        assert _told(_of_a()) is None and _told(_of_a(), a_list(SEP, SOLAR)) is None

    def test_a_row_of_the_table_has_no_count_to_hold_against_the_list(self):
        """Then it is the company's name on the list, and the class of the row, that have to be there."""
        row, lists = {"shares": None, "filing_type": "DEF 14A"}, a_list(SEP, _usd(*CL_A, 600), _usd(*CL_C, 3000))
        assert _told(_of_a(**row), a_list(SEP, SOLAR)) is None
        assert _told(_of_a(share_class="Common Stock", **row), lists) is None

    def test_a_split_since_the_list(self):
        """The list counts the old shares, the cover the new ones."""
        e, lists = _of_a(shares_outstanding=300_000), a_list(SEP, _usd(*CL_A, 1000), _usd(*CL_C, 3000))
        assert _told(e, lists, then=SharesOutstanding(1_260_000, SEP, {})) is None
        assert _rows_of(_told(e, lists, then=SharesOutstanding(42_000, SEP, {}))) == [("C", 3000, 10.0, None)]

    def test_a_split_since_the_count(self):
        """The cover is of July, and the manager's list of June has a tenth of the shares, worth the same."""
        july = TWO._replace(count=SharesOutstanding(TWO.count.total, "2026-07-31", TWO.count.by_class))
        e, now = _of_a(event_date=JUN, source_date="2026-08-10", shares=100), a_list(SEP, _usd(*CL_A, 1000), _usd(*CL_C, 3000))
        assert _told(e, a_list(JUN, _usd(*CL_A, 100, at=500), _usd(*CL_C, 300, at=500)), now, company=july) is None
        assert _rows_of(_told(e, a_list(JUN, _usd(*CL_A, 1000), _usd(*CL_C, 3000)), now, company=july)) == [("C", 3000, 10.0, None)]

    def test_what_an_included_manager_states_itself_is_that_managers(self):
        """`_without_anothers`, which asks the graph."""
        lists = a_list(SEP, _usd(*CL_A, 1000), _usd(*CL_C, 3000), (*CL_C, (500, 25_000), "2"), includes={2: "77"})
        with patch.object(own_lists, "_without_anothers", lambda e, listed, rows: [r for r in rows if not r.get("managers")]):
            assert _rows_of(_told(_of_a(), lists)) == [("C", 3000, 10.0, None)]
