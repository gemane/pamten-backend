"""The class total of a typed Schedule 13D/G, and what its count is made of
(findings item 473).

A cover typed before December 2024 seldom writes the total its percent is of,
so the statement was never divided by a newer one: JoeBen Bevirt's 95,277,964
shares of Joby stood at the 13.56 % they were in March 2024, beside holders
divided by the 980 M shares there are now. The total is worked back as for a
structured schedule, while the count still stands. The texts are trimmed from
the filings named."""
from datetime import date
from unittest.mock import patch

import pytest

from app.scraper import sec_13dg, sec_13dg_text, sec_client, sec_filer
from app.scraper.sec_holdings import MAKEUP_KEYS, _parse_holding_filing_text


class _Day(date):
    """The day these tests are read on: a form's window is measured from today."""
    @classmethod
    def today(cls):
        return cls(2026, 12, 30)


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    monkeypatch.setattr(sec_13dg, "date", _Day)


# 0001819848-24-000131, filed 2024-03-11
JOBY = (
    "SCHEDULE 13D Under the Securities Exchange Act of 1934 (Amendment No. 1) Joby Aviation, Inc. (Name of Issuer) "
    "Common Stock (Title of Class of Securities) G65163100 (CUSIP Number) August 24, 2022 (Date of Event Which "
    "Requires Filing of This Statement) CUSIP No. G65163100 13D Page 1 of 5 pages 1 Names of Reporting Persons "
    "JoeBen Bevirt 2 Check the Appropriate Box if a Member of a Group (a) o (b) o 3 SEC Use Only 4 Source of Funds "
    "(See Instructions) OO/PF 5 Check if disclosure of legal proceedings is required pursuant to Items 2(d) or 2(e) o "
    "6 Citizenship or Place of Organization United States NUMBER OF SHARES BENEFICIALLY OWNED BY EACH REPORTING PERSON "
    "WITH 7 Sole Voting Power 95,277,964 8 Shared Voting Power 0 9 Sole Dispositive Power 95,277,964 10 Shared "
    "Dispositive Power 0 11 Aggregate Amount Beneficially Owned by Each Reporting Person 95,277,964 12 Check if the "
    "Aggregate Amount in Row (11) Excludes Certain Shares o 13 Percent of Class Represented by Amount in Row (11) "
    "13.56% 14 Type of Reporting Person IN CUSIP No. G65163100 13D Page 2 of 5 pages Explanatory Note This Amendment "
    "No. 1 amends and supplements the Statement on Schedule 13D relating to the common stock of Joby Aviation, Inc. "
    "Item 4. Purpose of Transaction. Item 4 of the Schedule 13D is hereby amended and supplemented as follows: 10b5-1 "
    "Trading Plans {plans}Item 5. Interest in Securities of the Issuer. (a) – (b) • Amount beneficially owned: "
    "95,277,964 • Percent of Class: 13.56% {held}(c) The Reporting Person sold shares of Common Stock during the past "
    "60 days. {trades}Item 6. Contracts, Arrangements, Understandings or Relationships with Respect to Securities of "
    "the Issuer. {contracts}")
PLAIN = JOBY.format(plans="", held="", trades="", contracts="")
IMPLIED = round(95_277_964 / 0.1356)                                   # 702,639,852
#: at 5 % sharp and the last word: the holder is at 5 % or less from that day on
CEASED = PLAIN.replace("13.56%", "5.0%") + (
    " (e) On March 8, 2024, the Reporting Person ceased to be the beneficial owner of more than five percent of the shares "
    "of Common Stock.")


class TestTheTotal:
    COUNT, PERCENT = 95_277_964, 13.56

    def _read(self, text=PLAIN, count=COUNT, percent=PERCENT, form="SC 13D/A", filed="2024-03-11", final=None):
        return sec_13dg.total_on_paper(text, count, percent, form, filed, final)

    def test_it_is_worked_back_where_the_schedule_writes_none(self):
        assert self._read() == (IMPLIED, False)                        # judged like any total nobody states

    def test_one_the_schedule_writes_is_taken_at_any_age(self):
        # Bevco's 13D/A on AB InBev of 2020
        words = " based on a total of 1,730,242,027 shares issued and outstanding"
        assert self._read(PLAIN + words, filed="2008-01-02", percent=4.0) == (1_730_242_027, True)

    def test_one_written_in_other_words_is_stated_too(self):
        # Exor's 13G/A on Novagold (0001193125-24-257042), a note under the percent
        words = " * Based on 334,567,187 common shares outstanding at September 25, 2024 as reported in the Issuer’s Form 10-Q"
        assert self._read(PLAIN + words, count=20_199_418, percent=6.0) == (334_567_187, True)
        # one that does not give the percent is another number: not taken, and nothing is stated
        assert self._read(PLAIN + words) == (IMPLIED, False)

    def test_a_last_report_speaks_for_no_later_day(self):
        # FMR on Verisign, 4.098 % on 2012-11-13; and the box ticked at 5 % sharp
        assert self._read(count=6_391_658, percent=4.098, form="SC 13G/A") == (None, False)
        assert self._read(percent=5.0) == (round(95_277_964 / 0.05), False)
        assert self._read(percent=5.0, final=True) == (None, False)
        assert self._read(percent=13.56, final=True) == (IMPLIED, False)       # over 5 % the box is a mistake (item 306)

    @pytest.mark.parametrize("form, filed, stands", [
        ("SC 13D/A", "2021-12-31", True), ("SC 13D/A", "2021-12-29", False),   # five years
        ("SC 13G", "2024-01-01", True), ("SC 13G/A", "2024-11-14", True),      # owed on a change since 2024
        ("SC 13G/A", "2023-12-31", False), ("SC 13G", "2016-02-12", False),    # yearly before
        ("SC 13D", None, False), (None, "2024-03-11", False),
    ])
    def test_it_stands_as_long_as_the_forms_statement_does(self, form, filed, stands):
        assert self._read(form=form, filed=filed) == ((IMPLIED, False) if stands else (None, False))

    def test_nothing_is_worked_back_from_a_ceiling_or_from_no_count(self):
        assert self._read(percent=None) == (None, False)
        assert self._read(count=None) == (None, False)


# State Street's 13G/A on Clorox (0000093751-24-000261): "Aggregated", and the count is in no power row
CLOROX = (
    "SCHEDULE 13G CLOROX CO/THE (NAME OF ISSUER) COMMON STOCK (TITLE OF CLASS OF SECURITIES) CUSIP NO: 189054109 13G "
    "Page 2 of 5 Pages 1. NAME OF REPORTING PERSON: STATE STREET CORPORATION 5. SOLE VOTING POWER 0 SHARES 6. SHARED "
    "VOTING POWER 5,329,376 7. SOLE DISPOSITIVE POWER 0 SHARES 8. SHARED DISPOSITIVE POWER 8,401,550 9. AGGREGATED "
    "AMOUNT BENEFICIALLY OWNED BY EACH REPORTING PERSON 8,410,519 10. CHECK BOX IF THE AGGREGATE AMOUNT IN ROW (9) "
    "EXCLUDES CERTAIN SHARES NOT APPLICABLE 11. PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 9 6.78% 12. TYPE OF "
    "REPORTING PERSON HC CUSIP NO: 189054109 13G Page 3 of 5 Pages ITEM 1. (A) NAME OF ISSUER CLOROX CO/THE")


def test_the_aggregated_amount_is_the_count():
    inv = {"primary_url": "https://www.sec.gov/clorox.htm", "investor_name": "STATE STREET CORP", "investor_cik": "0000093751",
           "form_type": "SC 13G/A", "accession": "0000093751-24-000261", "file_date": "2024-01-25"}
    with patch.object(sec_client, "_get_text", return_value=CLOROX), \
         patch.object(sec_13dg_text, "_issuer_matches", return_value=True):
        st = sec_13dg._read_cover(inv, "CLOROX CO /DE/", "0000021076", ["CLOROX CO /DE/"])
    assert (st.pct, st.shares, st.shares_total) == (6.78, 8_410_519, round(8_410_519 / 0.0678))


INDEX = ('<span class="companyName">Joby Aviation, Inc. (Subject)</span> <a href="x">CIK=0001819848</a>'
         '<table><tr><td><a href="/Archives/edgar/data/1819848/a.txt">doc</a></td><td>SC 13D/A</td></tr></table>')
DOC = "https://www.sec.gov/Archives/edgar/data/1819848/a.txt"
FEED_ROW = {"form_type": "SC 13D/A", "file_date": "2024-03-11", "accession": "0001819848-24-000131",
            "index_url": "https://www.sec.gov/Archives/edgar/data/1819848/000181984824000131/0001819848-24-000131-index.htm"}


def _toyota(**more):
    """Its schedule of 2026-06-30 states the total."""
    return {"investor_name": "Toyota Motor Corp/", "investor_cik": "0001094517", "form_type": "SCHEDULE 13D/A",
            "file_date": "2026-06-30", "event_date": "2026-06-29", "stake_percent": 13.1, "shares": 128_454_401,
            "shares_outstanding": 980_567_947, "share_class": "Common Stock", "total_stated": True, "until": None, **more}


class TestTheIssuersScrape:
    def _fetch(self, text=PLAIN, row=FEED_ROW, beside=None, changes=None):
        with patch.object(sec_13dg_text, "_fetch_filing_index", return_value=("Bevirt JoeBen", "0001877280", DOC)), \
             patch.object(sec_client, "_get_text", return_value=text), \
             patch.object(sec_13dg, "_issuer_counts", return_value=lambda day: None), \
             patch.object(sec_13dg, "_rights_changes", return_value=lambda after, until: changes), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            [f] = sec_13dg.fetch_ownership_filings("Joby Aviation, Inc.", "0001819848", entries=[row],
                                                   beside=[_toyota()] if beside is None else beside)
        return f

    def test_the_count_is_divided_by_the_newest_total(self):
        f = self._fetch()
        assert f["stake_percent"] == pytest.approx(9.7166, abs=0.0001)
        assert (f["filed_stake_percent"], f["shares_outstanding"], f["denominator_date"]) == (13.56, 980_567_947, "2026-06-30")

    def test_one_nobody_answers_for_any_more_stays_as_filed(self):
        f = self._fetch(row=dict(FEED_ROW, file_date="2021-12-01"))
        assert (f["stake_percent"], f["shares_outstanding"], f["denominator_date"]) == (13.56, None, None)

    def test_a_split_leaves_it_as_filed(self):
        # Super Micro's holders of 2024: ten times the shares since
        f = self._fetch(beside=[_toyota(shares_outstanding=7_100_000_000)])
        assert (f["stake_percent"], f["denominator_date"]) == (13.56, None)

    def test_a_count_with_shares_still_to_be_issued_stays_as_filed(self):
        # PHC's on Senseonics (13D/A of 2023-03-20): the warrants stand in Item 5, not on the cover page
        f = self._fetch(JOBY.format(plans="", trades="", contracts="",
                                    held="includes 2,000,000 shares issuable upon the exercise of stock options "))
        assert f["unissued_shares"] is True and f["counts_unissued"] is True
        assert (f["stake_percent"], f["denominator_date"]) == (13.56, None)

    def test_what_a_plan_speaks_of_is_not_in_the_count(self):
        # Pavel Baudiš's kind: the whole document was read, so a plan's options held the count back
        f = self._fetch(JOBY.format(plans="shares issuable upon the exercise of stock options may be sold. ", held="", trades="",
                                    contracts=""))
        assert f["unissued_shares"] is False and f["stake_percent"] == pytest.approx(9.7166, abs=0.0001)

    def test_a_ceiling_and_a_last_report_give_no_total(self):
        for text in (PLAIN.replace("13.56%", "Less than 5%"), CEASED):
            f = self._fetch(text)
            assert (f["stake_percent"], f["shares_outstanding"], f["denominator_date"]) == (5.0, None, None)

    def test_a_worked_back_total_divides_nobody_alone(self):
        # it agrees with itself whatever the two numbers mean (item 248): the older holder keeps its percent
        older = _toyota(file_date="2023-05-01", event_date="2023-05-01", total_stated=False, shares_outstanding=700_000_000,
                        shares=91_700_000)
        near = [older]
        with patch.object(sec_13dg.copy, "deepcopy", side_effect=lambda x: x):      # the ones beside, as they are judged
            f = self._fetch(beside=near)
        assert f["denominator_date"] is None and older["stake_percent"] == pytest.approx(13.0509, abs=0.0001)


class TestTheHoldersScrape:
    """The same document reached from the holder's own page: one reading (item 261)."""

    def _row(self, text=PLAIN, form="SC 13D/A", filed="2024-03-11"):
        pages = {sec_client._filing_index_url("0001877280", "0001819848-24-000131"): INDEX, DOC: text}
        with patch.object(sec_client, "_get_text", side_effect=lambda url, params=None: pages[url]):
            return _parse_holding_filing_text("0001877280", "0001819848-24-000131", "Bevirt JoeBen", form, filed)

    def test_it_reads_the_same_total(self):
        assert self._row()["shares_outstanding"] == IMPLIED
        assert self._row(filed="2021-12-01")["shares_outstanding"] is None
        assert self._row(filed=None)["shares_outstanding"] is None

    @pytest.mark.parametrize("plans, held, word, may", [
        ("", "", False, False), ("", "includes 2,000,000 shares issuable upon the exercise of stock options ", True, True),
        ("shares issuable upon the exercise of stock options may be sold. ", "", False, False),
        # no word of it, but the percentage is of the shares there are and the filer's own together
        ("", "based on 607,361,888 shares of Common Stock outstanding ", False, True)])
    def test_it_says_whether_the_count_may_hold_shares_still_to_be_issued(self, plans, held, word, may):
        """Only the issuer's side did, so the holder's own scrape took the mark off (findings item 252)."""
        text = JOBY.format(plans=plans, held=held, trades="", contracts="")
        row, theirs = self._row(text), TestTheIssuersScrape()._fetch(text)
        assert (row["unissued_shares"], row["counts_unissued"], row["held_shares"]) == (word, may, None)
        assert {k: row[k] for k in MAKEUP_KEYS} == {k: theirs[k] for k in MAKEUP_KEYS}

    def test_a_ceiling_and_a_last_report_give_none(self):
        assert self._row(PLAIN.replace("13.56%", "Less than 5%"))["shares_outstanding"] is None
        assert self._row(PLAIN.replace("13.56%", "4.9%"))["shares_outstanding"] is None
        row = self._row(CEASED)
        assert row["final_report"] and (row["percent"], row["shares_outstanding"]) == (5.0, None)

    def test_the_holdings_list_passes_the_day_on(self):
        from app.scraper.sec_holdings import fetch_filer_holdings
        subs = {"filings": {"recent": {"form": ["SC 13D/A"], "accessionNumber": ["0001819848-24-000131"],
                                       "filingDate": ["2024-03-11"], "primaryDocument": ["a.txt"]}, "files": []}}
        pages = {sec_client._filing_index_url("0001877280", "0001819848-24-000131"): INDEX, DOC: PLAIN}
        with patch("app.scraper.sec_client._submissions", return_value=subs), \
             patch.object(sec_filer, "names_since", return_value=["Bevirt JoeBen"]), \
             patch.object(sec_client, "_get_text", side_effect=lambda url, params=None: pages[url]):
            [holding] = fetch_filer_holdings("0001877280")
        assert (holding["stake_percent"], holding["shares_outstanding"]) == (13.56, IMPLIED)


# Nathaniel Ru's 13G/A on Sweetgreen (0001193125-24-035679): the cover says "see Item 4 herein"
SWEETGREEN = (
    "SCHEDULE 13G Sweetgreen, Inc. (Name of Issuer) Class A Common Stock (Title of Class of Securities) CUSIP No. "
    "87043Q108 1. Names of Reporting Persons Nathaniel Ru 5. Sole Voting Power 6,714,000 shares (See Item 4 herein) "
    "9. Aggregate Amount Beneficially Owned by Each Reporting Person 6,714,000 shares (See Item 4 herein) 11. Percent "
    "of Class Represented by Amount in Row 9 5.83% of Common Stock (See Item 4 herein) 12. Type of Reporting Person IN "
    "{other}Item 1. (a) Name of Issuer: Sweetgreen, Inc. Item 4. Ownership (a) Amount Beneficially Owned: {item4}(b) "
    "Percent of Class: 5.83% Item 5. Ownership of Five Percent or Less of a Class Not applicable. {after}")
SWEETGREEN_COVER = SWEETGREEN.split("{other}")[0]
OPTIONS = ("Includes 3,577,253 shares of Class B Common Stock held by the Revocable Trust and 2,555,843 shares of Class A "
           "Common Stock issuable pursuant to stock options exercisable within 60 days of December 31, 2023. ")


class TestWhatTheCountIsMadeOf:
    def _said(self, text, cover, form="SC 13G/A"):
        return sec_13dg_text.counts_unissued_shares(sec_13dg_text.explained_on_paper(text, cover, form))

    def _sweetgreen(self, other="", item4="", after=""):
        return self._said(SWEETGREEN.format(other=other, item4=item4, after=after), SWEETGREEN_COVER)

    def test_item_4_of_a_13g_says_it(self):
        assert self._sweetgreen(item4=OPTIONS) is True
        assert self._sweetgreen() is False

    def test_a_reference_to_item_4_is_no_item_4(self):
        # behind it stand the other persons' pages; and Item 5 is not where Item 4 names it
        assert self._sweetgreen(other=OPTIONS) is False
        # Bank of New York Mellon's Item 4
        assert self._sweetgreen(item4="See Item 5 through 9 and 11 of cover page(s). " + OPTIONS) is True

    def test_what_stands_elsewhere_is_not_about_the_count(self):
        assert self._sweetgreen(after=OPTIONS) is False                # an exhibit, a signature's note

    def test_the_forms_own_instruction_is_nobodys_statement(self):
        # printed under Item 4 of State Street's 13G on HP (0000093751-24-000757)
        printed = ("Instruction. For computations regarding securities which represent a right to acquire an underlying "
                   "security see §240.13d-3(d)(1). ")
        assert self._sweetgreen(item4=printed) is False
        assert self._sweetgreen(item4=printed + OPTIONS) is True

    def test_the_filers_own_page_says_it_with_its_notes(self):
        noted = SWEETGREEN_COVER + "1 " + OPTIONS
        assert self._said(noted + "Item 1. (a) Name of Issuer: Sweetgreen, Inc. Item 4. Ownership 5.83% Item 5. None", noted) is True

    def test_of_a_13d_it_is_item_5(self):
        def said(**at):
            text = JOBY.format(**{"plans": "", "held": "", "trades": "", "contracts": "", **at})
            return self._said(text, text, "SC 13D/A")                  # one filer: its page runs into the items
        assert said(held=OPTIONS) is True
        assert said(plans=OPTIONS) is False                            # what may be bought is not held
        assert said(trades=OPTIONS) is False                           # paragraph (c), the last sixty days
        assert said(contracts=OPTIONS) is False                        # an award's terms
        text = JOBY.format(plans="", held="held directly. ", trades=OPTIONS, contracts="").replace("(c) The", "(c) the")
        assert self._said(text, text, "SC 13D/A") is False             # … in whatever case it begins
        text = PLAIN.split("(c) The")[0] + "Signature After reasonable inquiry … Exhibit 99.1 " + OPTIONS
        assert self._said(text, text, "SC 13D/A") is False             # an amendment of Item 5 alone, and its exhibits

    @pytest.mark.parametrize("heading", [
        "Item 1(a). Name of Issuer", "Item 1. Security and Issuer", "ITEM 1: NAME OF ISSUER", "Item 1 Security and Issuer",
        "Item 2. Identity and Background", "Item 4. Purpose of Transaction", "Item 5. Interest in Securities of the Issuer"])
    def test_the_filers_page_ends_where_the_items_begin(self, heading):
        cover = SWEETGREEN_COVER + heading + " " + OPTIONS
        assert self._said("", cover) is False
        assert self._said("", SWEETGREEN_COVER + OPTIONS + heading) is True
