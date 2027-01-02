"""Every holder the issuer's own ownership table names (findings item 99).

Fixtures: the ownership tables of the real 2026 proxies of Sirius XM, Occidental
and DaVita (the tables only, cut from the filings)."""
import pathlib
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from app.scraper import proxy_statement as ps
from app.scraper.table_pass import _last_table, covers_row, named_in_table

FIX = pathlib.Path(__file__).parent / "fixtures" / "proxy_table"


def _rows(name):
    return ps.read_holder_rows((FIX / f"{name}.html").read_text())


@pytest.mark.parametrize("cell, name", [
    ("BlackRock, Inc. 3", "BlackRock, Inc."),
    ("D. James Bidzos (5 )", "D. James Bidzos"),
    ("Kathleen A. Waters 5", "Kathleen A. Waters"),
    ("Warren E. Buffett and affiliated entities", "Warren E. Buffett"),
    ("John C. Malone c/o Liberty Media Corporation", "John C. Malone"),
    ("Patrick W. Galley c/o", "Patrick W. Galley"),           # the street was cut first (item 152)
    ("Patrick W. Galley c/o 360 South Rosemary Avenue", "Patrick W. Galley"),
    ("Costco Wholesale Corporation", "Costco Wholesale Corporation"),
    ("The Vanguard Group (2)", "The Vanguard Group"),
    ("Dodge & Cox", "Dodge & Cox"),
    ("3M Company", "3M Company"),
    # findings item 164: the address is cut from its first number, and from "P.O. Box"
    ("Slate Path Capital LP (3) 717 5 th Avenue, 16 th Fl. New York, New York 10022", "Slate Path Capital LP"),
    ("T. Rowe Price Associates, Inc. (4) 1307 Point Street Baltimore, Maryland 21231", "T. Rowe Price Associates, Inc."),
    ("Capital Ventures International (7) P.O. Box 897, Windward 1, Grand Cayman", "Capital Ventures International"),
    ("Claire H. Bristow P. O. Box 1234", "Claire H. Bristow"),
    ("Walter Maquire, Sr., PO Box 129, Keller, VA 23401", "Walter Maquire, Sr."),
    ("Wells Fargo Bank NA For Blandin Trust PO Box 1533", "Wells Fargo Bank NA For Blandin Trust"),
    ("Poboxer Holdings LLC", "Poboxer Holdings LLC"),
])
def test_holder_name(cell, name):
    assert ps.holder_name(cell) == name


class TestReadHolderRows:
    def test_sirius_xm_names_berkshire_vanguard_and_malone_as_its_5_percent_holders(self):
        rows = _rows("sirius_xm_def14a_2026")
        big = {r["name"]: max(r["percents"]) for r in rows if any(p >= 5 for p in r["percents"])}
        assert big == {"Berkshire Hathaway Inc.": 37.1, "The Vanguard Group": 5.4, "John C. Malone": 6.6}
        assert "Gregory B. Maffei" in [r["name"] for r in rows]          # the directors are listed too

    def test_occidental_lists_the_group_by_its_controlling_person(self):
        rows = _rows("occidental_def14a_2026")
        assert rows[0] == {"name": "Warren E. Buffett", "percents": [32.43]}
        assert not any("group" in r["name"].lower() and "vanguard" not in r["name"].lower() for r in rows)

    def test_davita_strips_the_footnote_number(self):
        names = [r["name"] for r in _rows("davita_def14a_2026")]
        assert names[:2] == ["Warren E. Buffett", "BlackRock, Inc."]

    def test_no_table_no_rows(self):
        assert ps.read_holder_rows("<html><table><tr><td>Revenue</td><td>12</td></tr></table></html>") == []


def _subs(rows, cik="908937"):
    return {"cik": cik, "filings": {"recent": {
        "form": [r[0] for r in rows], "filingDate": [r[1] for r in rows],
        "accessionNumber": [r[2] for r in rows], "primaryDocument": [r[3] for r in rows]}}}


class TestLatestTableFiling:
    TODAY = date(2026, 11, 10)

    def test_the_newest_proxy_within_18_months(self):
        subs = _subs([("10-Q", "2026-10-29", "1-26-1", "q.htm"),
                      ("DEF 14A", "2026-04-10", "0001104659-26-041777", "tm261591-1_def14a.htm"),
                      ("DEF 14A", "2025-04-11", "2-25-1", "old.htm")])
        assert ps.latest_table_filing(subs, self.TODAY) == {
            "form": "DEF 14A", "date": "2026-04-10",
            "url": "https://www.sec.gov/Archives/edgar/data/908937/000110465926041777/tm261591-1_def14a.htm"}

    def test_a_10ka_part_iii_stands_in(self):
        subs = _subs([("10-K/A", "2026-04-24", "0001140361-26-016758", "ef.htm")], cik="0002041610")
        assert ps.latest_table_filing(subs, self.TODAY)["form"] == "10-K/A"

    @pytest.mark.parametrize("document", ["", "0001.txt"])
    def test_a_proxy_of_edgars_first_years_is_read_from_its_submission(self, document):
        # findings item 444: Launch Media, HomeServices.com: the document alone is a 404
        subs = _subs([("DEF 14A", "2001-03-30", "0001090445-01-000003", document)], cik="0001090445")
        assert ps.latest_table_filing(subs, date(2001, 10, 1))["url"] == (
            "https://www.sec.gov/Archives/edgar/data/1090445/000109044501000003/0001090445-01-000003.txt")

    @pytest.mark.parametrize("document", ["file001.txt", "20001.txt", "0001.txt.htm", "d1512g.txt"])
    def test_a_named_document_has_its_own_address(self, document):
        subs = _subs([("DEF 14A", "2001-03-30", "0001090445-01-000003", document)], cik="0001090445")
        assert ps.latest_table_filing(subs, date(2001, 10, 1))["url"].endswith("/000109044501000003/" + document)

    def test_too_old_or_none(self):
        assert ps.latest_table_filing(_subs([("DEF 14A", "2025-04-01", "1", "d.htm")]), self.TODAY) is None
        assert ps.latest_table_filing(_subs([("DEFA14A", "2026-04-01", "1", "d.htm")]), self.TODAY) is None
        assert ps.latest_table_filing({}, self.TODAY) is None


class TestTheFilingThatCarriesTheTable:
    """findings item 298: a 10-K/A is filed for Part III — or for anything
    else; LENSAR's Amendment No. 2 corrects an audit report and has no table."""
    TODAY = date(2026, 12, 19)
    WITH = ("<html><table><tr><td>Name of Beneficial Owner</td><td>Shares</td><td>Percent</td></tr>"
            "<tr><td>North Run Capital, LP</td><td>9,000,000</td><td>54.7%</td></tr>"
            "<tr><td>Nicholas T. Curtis</td><td>1,500,000</td><td>9.0%</td></tr></table></html>")
    WITHOUT = "<html><p>EXPLANATORY NOTE</p><table><tr><td>Revenue</td><td>12</td></tr></table></html>"
    SUBS = _subs([("10-K/A", "2026-12-18", "0001193125-26-503186", "amendment2.htm"),
                  ("8-K", "2026-11-01", "1-26-9", "8k.htm"),
                  ("DEF 14A", "2026-06-23", "0001193125-26-279484", "proxy.htm"),
                  ("10-K/A", "2026-04-30", "0001193125-26-197477", "amendment1.htm")], cik="1320350")

    def _latest(self, subs, pages):
        asked = []

        def get(url):
            asked.append(url.rsplit("/", 1)[-1])
            return pages[asked[-1]]
        with patch("app.scraper.sec_client._get_text", side_effect=get):
            return ps.latest_table(subs, self.TODAY), asked

    def test_the_rows_are_read_from_the_fixture(self):
        assert ps.read_holder_rows(self.WITH) and not ps.read_holder_rows(self.WITHOUT)

    def test_an_amended_annual_report_without_a_table_gives_way_to_the_proxy_before_it(self):
        (filing, html), asked = self._latest(self.SUBS, {"amendment2.htm": self.WITHOUT, "proxy.htm": self.WITH})
        assert (filing["form"], filing["date"], html) == ("DEF 14A", "2026-06-23", self.WITH)
        assert asked == ["amendment2.htm", "proxy.htm"]

    def test_one_with_its_part_iii_is_the_table(self):
        (filing, html), asked = self._latest(self.SUBS, {"amendment2.htm": self.WITH})
        assert (filing["form"], filing["date"], html) == ("10-K/A", "2026-12-18", self.WITH)
        assert asked == ["amendment2.htm"]

    def test_a_proxy_is_the_table_by_its_form(self):
        # a table the reader cannot find is still the newest proxy's: nothing older is asked
        subs = _subs([("DEF 14A", "2026-06-23", "1-26-1", "proxy.htm"), ("10-K/A", "2026-04-30", "1-26-2", "a1.htm")])
        (filing, html), asked = self._latest(subs, {"proxy.htm": self.WITHOUT})
        assert (filing["form"], html, asked) == ("DEF 14A", self.WITHOUT, ["proxy.htm"])

    def test_two_empty_amendments_reach_the_older_one_with_a_table(self):
        subs = _subs([("10-K/A", "2026-12-18", "1-26-3", "a2.htm"), ("10-K/A", "2026-08-01", "1-26-2", "a1b.htm"),
                      ("10-K/A", "2026-04-30", "1-26-1", "a1.htm")])
        (filing, _), asked = self._latest(subs, {"a2.htm": self.WITHOUT, "a1b.htm": self.WITHOUT, "a1.htm": self.WITH})
        assert filing["date"] == "2026-04-30" and asked == ["a2.htm", "a1b.htm", "a1.htm"]

    def test_no_filing_carries_one_no_table(self):
        subs = _subs([("10-K/A", "2026-12-18", "1-26-3", "a2.htm")])
        found, asked = self._latest(subs, {"a2.htm": self.WITHOUT})
        assert found is None and asked == ["a2.htm"]

    # lululemon's list of 2026: two proxies of one contested election, and the proxy of the year before
    CONTESTED = [("DEFC14A", "2026-05-18", "0001213900-26-058095", "own.htm"),
                 ("DEFC14A", "2026-04-10", "0001193125-26-151437", "wilson.htm"),
                 ("DEF 14A", "2025-08-29", "0001397187-25-000032", "lastyear.htm")]
    BLOCK = ('<div class="companyInfo"><span class="companyName">{} ({}) <acronym title="Central Index Key">CIK</acronym>: '
             '<a href="/cgi-bin/browse-edgar?CIK={}&amp;action=getcompany">{} (see all company filings)</a></span></div>')
    LULULEMON, WILSON = ("lululemon athletica inc.", "0001397187"), ("Wilson Dennis J.", "0001407029")

    def _index(self, filer, subject=LULULEMON):
        return "".join(self.BLOCK.format(name, role, cik, cik) for (name, cik), role in ((filer, "Filed by"), (subject, "Subject")))

    def test_the_proxy_of_a_contested_election_is_the_table_when_the_company_filed_it(self):
        """Findings item 482. EDGAR lists the opponent's paper with the company it is about."""
        pages = {"0001213900-26-058095-index.htm": self._index(self.LULULEMON), "own.htm": self.WITH}
        (filing, html), asked = self._latest(_subs(self.CONTESTED, cik="1397187"), pages)
        assert (filing["form"], filing["date"], html) == ("DEFC14A", "2026-05-18", self.WITH)
        assert asked == ["0001213900-26-058095-index.htm", "own.htm"]

    def test_the_opponents_gives_way_to_the_filing_before_it(self):
        # whatever it holds: the table of an opponent's paper is a copy, and as often there is none
        pages = {"0001193125-26-151437-index.htm": self._index(self.WILSON), "lastyear.htm": self.WITH}
        (filing, _), asked = self._latest(_subs(self.CONTESTED[1:], cik="1397187"), pages)
        assert (filing["form"], filing["date"]) == ("DEF 14A", "2025-08-29")
        assert asked == ["0001193125-26-151437-index.htm", "lastyear.htm"]
        assert self._latest(_subs(self.CONTESTED[1:2], cik="1397187"), pages) == (None, ["0001193125-26-151437-index.htm"])

    def test_nothing_filed_asks_nothing(self):
        assert self._latest(_subs([("10-Q", "2026-10-29", "1-26-1", "q.htm")]), {}) == (None, [])

    def test_every_candidate_newest_first(self):
        assert [(f["form"], f["date"]) for f in ps.table_filings(self.SUBS, self.TODAY)] == [
            ("10-K/A", "2026-12-18"), ("DEF 14A", "2026-06-23"), ("10-K/A", "2026-04-30")]


class TestTheTableInForce:
    """`table_pass._last_table`: a company's table is one of the last 550 days, a gone company's one of the
    550 days before it left (findings item 444; the user, 2026-12-31)."""
    PROXY = ("DEF 14A", "2022-04-12", "0001193125-22-101111", "proxy.htm")          # Twitter's last
    OLD = ("DEF 14A", "2019-04-10", "0001193125-19-101111", "old.htm")

    def _last(self, rows, left="2022-10-27", pages=None):
        asked = []

        def get(url):
            asked.append(url.rsplit("/", 1)[-1])
            return (pages or {}).get(asked[-1], "<html></html>")
        with patch("app.scraper.sec_client._get_text", side_effect=get), \
             patch("app.scraper.sec_class_end.left_on", return_value=left) as self.left_on:
            found = _last_table("0001418091", _subs(rows, cik="0001418091"))
        return found and (found[0]["form"], found[0]["date"]), asked

    def test_a_gone_companys_last_table_counts_from_the_day_it_left(self):
        assert self._last([self.PROXY, self.OLD]) == (("DEF 14A", "2022-04-12"), ["proxy.htm"])
        assert self.left_on.call_args.args[0] == "0001418091"

    def test_the_age_is_the_same_as_a_living_ones(self):
        left = date(2022, 4, 12) + timedelta(days=ps.TABLE_MAX_AGE_DAYS)
        assert self._last([self.PROXY], left.isoformat())[0] == ("DEF 14A", "2022-04-12")
        assert self._last([self.PROXY], (left + timedelta(days=1)).isoformat()) == (None, [])

    def test_a_company_that_goes_on_has_none(self):
        # Office Properties: its last proxy is older than 550 days, it reports on
        assert self._last([self.PROXY], left=None) == (None, [])

    def test_a_young_table_asks_nobody_about_the_day(self):
        young = ("DEF 14A", (date.today() - timedelta(days=200)).isoformat(), "0001193125-26-101111", "young.htm")
        assert self._last([young, self.PROXY]) == ((young[0], young[1]), ["young.htm"])
        self.left_on.assert_not_called()

    @pytest.mark.parametrize("rows", [[], [("DEFA14A", "2022-04-12", "1-22-1", "a.htm"), ("10-K", "2022-02-16", "1-22-2", "k.htm")]])
    def test_a_company_that_never_filed_one_asks_nothing(self, rows):
        assert self._last(rows) == (None, [])
        self.left_on.assert_not_called()

    def test_an_amended_report_without_a_table_gives_way_here_too(self):
        # Spansion: a 10-K/A of the summer before the merger, the proxy of that spring
        amended = ("10-K/A", "2022-07-08", "0001193125-22-202222", "amended.htm")
        assert self._last([amended, self.PROXY]) == (("DEF 14A", "2022-04-12"), ["amended.htm", "proxy.htm"])

    def test_no_record_no_table(self):
        with patch("app.scraper.sec_class_end.left_on") as left_on:
            assert _last_table("1", {}) is None
        left_on.assert_not_called()


TABLE = ["Berkshire Hathaway Inc.", "The Vanguard Group", "John C. Malone", "Warren E. Buffett",
         "Gregory B. Maffei", "Dodge & Cox"]


@pytest.mark.parametrize("aliases, expected", [
    (["BERKSHIRE HATHAWAY INC"], True),
    (["Warren Buffett"], True),
    (["BUFFETT WARREN E"], True),                         # EDGAR's reversed spelling
    (["VANGUARD GROUP INC"], True),
    (["Vanguard Capital Management LLC"], True),          # generous: a shared distinctive word
    (["DODGE & COX"], True),
    (["Apollo Investment Fund Iv Lp"], False),
    (["Starz Acquisition LLC", "Old QVC Group, Inc."], False),
    (["Loral Space & Communications Ltd"], False),
    (["Cna Financial Corp"], False),
    (["Capital Research Global Investors"], False),       # only stop words in common with nothing
    (["Liberty Media Corp"], False),                     # "c/o Liberty Media" was cut from Malone's row
    ([], False), ([""], False),
])
def test_named_in_table(aliases, expected):
    assert named_in_table(aliases, TABLE) is expected


def test_a_cell_naming_two_holders_matches_either():
    # Bank of America's 2026 proxy: one row for the group
    table = ["Warren E. Buffett/Berkshire Hathaway Inc.", "The Vanguard Group"]
    assert named_in_table(["BERKSHIRE HATHAWAY INC"], table)
    assert named_in_table(["BUFFETT WARREN E"], table)


def test_a_family_group_matches_the_familys_listed_member():
    # Lennar: the Miller family's 13D group (MP Alpha, the Miller Charitable Fund)
    # and the table's "Stuart Miller" (70.2 % of the votes)
    persons = ["MP ALPHA HOLDINGS LLLP", "THE MILLER CHARITABLE FUND, LLLP", "LMM FAMILY CORP"]
    assert named_in_table(persons, ["Stuart Miller", "The Vanguard Group", "BlackRock, Inc."])


@pytest.mark.parametrize("holder, row, expected", [
    ("M Partners Fund LP", "M PARTNERS FUND, L.P.", True),               # Compass Minerals lists it with 5.47 %, and ended it
    ("Global X Management CO LLC", "Global X Management Company LLC", True),
    ("Capital International Investors", "Capital International Investors (1 4 )", True),       # Astronics' footnote marks
    ("Capital International Investors, a division of Capital Research and Management Company",
     "Capital International Investors", True),                           # the other way round
    ("X Corp.", "X CORP", True),                                         # one letter, and the whole of both
    ("Capital International Investors", "Capital Research Global Investors", False),           # a sister
    ("Fund 1 Investments, LLC", "M Partners Fund LP", False),
    ("M Partners Fund LP", "Fund", False), ("Fund", "M Partners Fund LP", False),              # a broken cell names nobody
    ("M Partners Fund LP", "HM Partners Fund LP", False),                # words, not letters
    ("", "Fund", False), ("M Partners Fund LP", "", False), ("", "", False),
])
def test_a_name_of_common_words_only_counts_as_a_whole(holder, row, expected):
    # findings item 467
    assert named_in_table([holder], ["BlackRock, Inc.", row]) is expected
    assert named_in_table(["Somebody Else", holder], [row]) is expected


# ── A row a statement covers, for the writing side (findings item 214) ────────

@pytest.mark.parametrize("alias, row, expected", [
    # the word that names the holder
    ("Vanguard Capital Management LLC", "The Vanguard Group", True),     # the successor unit covers the old row
    ("BlackRock Finance, Inc.", "BlackRock, Inc.", True),
    ("Crestview Partners II GP, L.P.", "Entities affiliated with Crestview", True),   # the leading word, anywhere in the other
    ("BUFFETT WARREN E", "Warren E. Buffett", True),                     # EDGAR's reversed spelling
    ("Stuart Miller", "THE MILLER CHARITABLE FUND, LLLP", True),         # a person and the family's vehicle
    ("MP ALPHA HOLDINGS LLLP", "Stuart Miller", False),
    ("Jeffrey T. Green", "Jeff T. Green", True),                         # the surname, not the first name
    ("Robert Green", "Robert Pera", False),
    # a word that says nothing about who holds: the 26 lost rows
    ("CVRV Acquisition LLC", "ML Acquisition Company, LLC", False),      # Camping World, 82.6 % of Class B
    ("Wellington Asset Trust", "River Road Asset Management, LLC", False),
    ("Harel Insurance Investments", "Migdal Insurance & Financial Holdings Ltd.", False),
    ("NET Power Energy Holdings", "Baker Hughes Energy Services LLC", False),
    ("", "BlackRock, Inc.", False), ("BlackRock, Inc.", "", False), ("LLC", "The Co", False),
    # no word names the holder: the whole name does (findings item 467)
    ("Capital International Investors", "CAPITAL INTERNATIONAL INVESTORS", True),
    ("Capital International Investors", "Capital International Inc /Ca/", False),
    ("Capital International Investors", "Capital Research Global Investors", False),
    ("M Partners Fund LP", "Fund 1 Investments, LLC", False),
])
def test_covers_row(alias, row, expected):
    assert covers_row([alias], [row]) is expected
    assert covers_row([row], [alias]) is expected          # no side is the "table" side


def test_covers_row_is_narrower_than_the_rule_that_keeps_a_statement_open():
    pair = (["CVRV Acquisition LLC"], ["ML Acquisition Company, LLC"])
    assert named_in_table(*pair) and not covers_row(*pair)
    assert covers_row(["Crestview Partners II GP, L.P.", "CVRV Acquisition LLC"],
                      ["Somebody Else", "Crestview Advisors, L.L.C."])   # any alias, any name of the cell
    assert not covers_row([], ["BlackRock, Inc."]) and not covers_row(["BlackRock, Inc."], [])


# ── A name the holder took only after its statement (findings item 479) ────────

BARCLAYS = ["BARCLAYS GLOBAL INVESTORS NA /CA/|2009-12-10", "BZW BARCLAYS GLOBAL INVESTORS NA|1999-06-09"]
YA_II = ["YA GLOBAL MASTER SPV, LTD.|2017-01-11", "YA GLOBAL MASTER SPV LLC|2009-05-20"]


def _of_the_trust(filed, parents=()):
    from app.former_names import names
    from app.scraper.table_pass import _names_beside
    return _names_beside(filed, "BlackRock Institutional Trust Company, N.A.", names(BARCLAYS), BARCLAYS, parents)


def test_the_names_of_a_holder_beside_its_statement():
    """Apple's proxy of 2026 names BlackRock, Inc. with 7.1 %, and a 13G/A
    Barclays Global Investors filed in 2007 answered for the row: the filer is
    BlackRock Institutional Trust Company today."""
    of = _of_the_trust("2007-01-18")
    assert of.since == ["BlackRock Institutional Trust Company, N.A."]
    assert of.then == ["BARCLAYS GLOBAL INVESTORS NA /CA/", "BZW BARCLAYS GLOBAL INVESTORS NA"]
    assert of.all == [*of.then, *of.since]
    # filed under the name it bears now: any name of its own, the older ones among them
    assert _of_the_trust("2012-02-13") == ([*of.since, *of.then], [])
    # nobody knows when it filed
    assert _of_the_trust("").since == []


def test_a_parents_name_speaks_as_ever():
    # its own name of today is its parent's: the parent's speaks like any parent's
    from app.scraper.table_pass import _names_beside
    assert _of_the_trust("2007-01-18", ["BlackRock, Inc."]).then[-1] == "BlackRock, Inc."
    of = _names_beside("2007-01-18", "Acme", None, ["Barclays Global Investors|2009-12-10"], ["Acme", None])
    assert of == (["Barclays Global Investors", "Acme"], ["Acme"])


def test_another_spelling_is_a_name_like_the_first():
    from app.scraper.table_pass import _names_beside
    assert _names_beside("2007-01-18", "Acme Example", ["ACME EXAMPLE CO", None, "Acme Example"], None) == (["Acme Example", "ACME EXAMPLE CO"], [])


@pytest.mark.parametrize("filed, row, named, answers", [
    ("2007-01-18", "BlackRock, Inc.", False, False),                       # one word of what it is called since
    ("2012-02-13", "BlackRock, Inc.", True, True),                         # its name when it filed
    ("2007-01-18", "Barclays PLC", True, True),
    ("2007-01-18", "BlackRock Institutional Trust Company, N.A.", True, True),       # the whole name names it, whenever
    ("2007-01-18", "BlackRock Institutional Trust Company, N.A., a unit of BlackRock", True, True),
    ("2007-01-18", "State Street Corporation", False, False)])
def test_a_later_name_speaks_as_a_whole(filed, row, named, answers):
    from app.scraper.table_pass import _answered
    of = _of_the_trust(filed)
    assert named_in_table(of.then, ["The Vanguard Group", row], of.since) is named
    assert covers_row(of.then, ["The Vanguard Group", row], of.since) is answers
    assert _answered({"names": [row]}, [of]) is answers
    assert not _answered({"names": [row]}, [])


def test_a_name_given_up_before_the_statement_counts_as_ever():
    # Morgan Stanley's proxy writes "MUFG … Tokyo …" for Mitsubishi UFJ, which has been
    # called otherwise since 2005 and filed in 2026
    from app.scraper.table_pass import _names_beside
    of = _names_beside("2026-02-05", "MITSUBISHI UFJ FINANCIAL GROUP INC", None, ["MITSUBISHI TOKYO FINANCIAL GROUP INC|2005-09-30"])
    assert of.since == [] and named_in_table(of.then, ["MUFG 4-5, Marunouchi 1-chome, Chiyoda-ku, Tokyo, Japan"], of.since)


@pytest.mark.parametrize("a, b", [
    ("YA Global Master SPV, Ltd.", "Sabby Volatility Warrant Master Fund, Ltd."),    # Mentari, 9.99 % of 2024
    ("OSREC Feeder, LP", "Owl Rock Capital Feeder LLC"), ("Dialectic Technology SPV LLC", "Seahawk SPV Investment LLC"),
    ("Alto Opportunity Master Fund, SPC", "Highbridge SPC")])
def test_how_a_fund_is_built_names_nobody(a, b):
    assert not named_in_table([a], [b]) and not covers_row([a], [b])
    assert named_in_table([a], [a]) and covers_row([a], [a])


# ── A row that bears the name a filer passed on to its parent (findings item 469) ──

def test_a_holder_filed_on_the_day_of_its_newest_statement():
    from app.scraper.table_pass import _passed_on
    statements = [{"owner": "old", "source_date": "2025-02-05"}, {"owner": "old", "source_date": "2024-01-31"},
                  {"owner": "fmr", "source_date": "2026-02-10"}, {"owner": "nobody knows", "source_date": None}]
    with patch("app.scraper.sec_writer.names_passed_on", return_value={}) as asked:
        _passed_on(statements, "2026-04-20")
    asked.assert_called_once_with({"old": "2025-02-05", "fmr": "2026-02-10", "nobody knows": ""}, "2026-04-20")


@pytest.mark.parametrize("row, found", [
    (["BlackRock, Inc."], ("new", {"old", "older"})),
    (["BLACKROCK INC and affiliates"], ("new", {"old", "older"})),
    (["Warren E. Buffett", "Example Holdings Inc."], ("top", {"example"})),     # a cell with two names
    (["BlackRock Fund Advisors"], (None, set())),                               # another company of the group
    (["The Vanguard Group"], (None, set()))])
def test_the_parent_a_row_names_and_who_passed_the_name_on(row, found):
    from app.scraper.table_pass import _heir_named
    blackrock = {"id": "new", "name": "BlackRock, Inc.", "cik": None}
    heirs = {"old": blackrock, "example": {"id": "top", "name": "Example Holdings, Inc.", "cik": None}, "older": dict(blackrock)}
    assert _heir_named(row, heirs) == found
