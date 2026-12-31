"""What a holding's percentage is of (findings item 239) — the class titles dev's
13D/G statements carry."""
from unittest.mock import patch

import pytest

from app.scraper import security_kind
from app.scraper.security_kind import DEBT, FUND_SERIES, PREFERRED, kind, names_a_note, of_the_line


@pytest.mark.parametrize("title, issuer, expected", [
    # one fund of a trust that issues several
    ("Genter Capital Taxable Quality Intermediate ETF", "Spinnaker ETF Series", FUND_SERIES),
    ("iShares J.P. Morgan EM Local Currency Bond ETF", "iShares, Inc.", FUND_SERIES),          # a bond ETF is a fund
    ("Invesco AAA CLO Floating Rate Note ETF", "Powershares Actively Managed Exchange-Traded Fund Trust", FUND_SERIES),
    ("WisdomTree Emerging Markets Local Debt Fund", "WisdomTree Trust", FUND_SERIES),
    ("State Street SPDR Dow Jones Global Real Estate ETF", "SPDR INDEX SHARES FUNDS", FUND_SERIES),
    ("Exchange Traded Fund", "iSHARES TRUST", FUND_SERIES),                                    # the kind of fund: the issuer tells
    ("Exchange Traded Fund", "PROSHARES TRUST", FUND_SERIES),
    ("Exchange-Traded Fund", "Invesco PowerShares Capital Management LLC", FUND_SERIES),
    # … and a fund that is the issuer
    ("WisdomTree Bitcoin Fund", "WisdomTree Bitcoin Fund", None),
    ("Exchange Traded Fund", "POWERSHARES DB SILVER FUND", None),
    ("Exchange Traded Fund", "PowerShares DB G10 Currency Harvest Fund", None),
    ("Closed End Fund", "NEW AMERICA HIGH INCOME FUND INC", None),
    ("Exchange Traded Fund", "FIRST TRUST EXCHANGE-TRADED FUND III", None),                    # cannot be told: left
    ("Common Shares of Beneficial Interest", "Nuveen Quality Municipal Income Fund", None),
    ("Dana Concentrated Dividend ETF", None, None),                                            # no issuer name, no verdict
    ("Exchange Traded Fund", None, None),
    # preferred shares, alone
    ("Remarketable Variable Rate MuniFund Term Preferred Shares", "Nuveen Municipal High Income Opportunity Fund", PREFERRED),
    ("Preferred Shares, without par value", None, PREFERRED),
    ("8.0% Series A Cumulative Redeemable Preferred Stock, par value $0.001 per share", None, PREFERRED),
    ("Auction Rate Preferred", None, PREFERRED),
    ("Preferred Stock and American Depositary Shares, each representing one share of Preferred Stock", None, PREFERRED),
    ("Series R Mandatory Redeemable Preferred Shares Series S Mandatory Redeemable Preferred Shares", None, PREFERRED),
    ("Municipal Auction Rate Preferred Series M Shares", None, PREFERRED),                     # one title, not a list
    # … and beside the company's own shares
    ("Series A Shares; Series B Shares; Dividend Preferred Shares; Series L Shares", None, None),
    ('Series A Shares ("A Shares"), Series B Shares ("B Shares"), Dividend Preferred Shares ("D Shares")', None, None),
    ('Series A Shares ("A Shares") Series B Shares ("B Shares") Dividend Preferred Shares ("D Shares") '
     'Series L Shares ("L Shares")', None, None),                                              # lines of their own on the cover (item 364)
    ("Dividend Preferred Shares Series L Shares", None, None), ("Preferred Stock Class B Stock", None, None),
    ("Class A Common Stock, par value $0.01 per share, Series A Mandatorily Convertible Preferred Stock", None, None),
    ("Common Stock, par value $0.00001 per share, and Depositary Shares representing 5.50% Series B Mandatory Convertible Preferred Stock", None, None),
    # debt
    ("Global Medium Term Notes Series A", "BARCLAYS PLC", DEBT),
    ("7.25% Senior Notes due 2030", None, DEBT),
    ("Convertible Debentures", None, DEBT),
    ("ETRACS Alerian MLP Infrastructure ETN Series B", "UBS AG", DEBT),
    # the company's own shares, whatever they are called
    ("Common Stock", "Apple Inc.", None),
    ("Common Shares of the Fund", "Tidal Trust I", None),                                      # "common" decides
    ("Ordinary Shares and Senior Notes due 2030", None, None),
    ("Series A Common Stock", None, None),
    ("Series B Shares", None, None),
    ("Series C Liberty Live Group Common Stock", None, None),
    ("American Depositary Shares, each representing two Ordinary Shares", None, None),
    ("Units, each consisting of one Class A ordinary share and one-half of one warrant", None, None),
    ("Empire State Realty Trust Inc", "Empire State Realty Trust, Inc", None),
    ("Noteholder Rights", None, None),                                                         # "note" as a word only
    ("", None, None), (None, None, None),
])
def test_what_the_percentage_is_of(title, issuer, expected):
    assert kind(title, issuer) == expected


@pytest.mark.parametrize("line, issuer, expected", [
    # one fund of the trust it was filed about (findings item 488)
    ("ISHARES IBONDS DEC 2034 TERM CORPORATE ETF", "iSHARES TRUST", FUND_SERIES),
    ("SPDR S&P 400 MID CAP VALUE ETF", "SPDR SERIES TRUST", FUND_SERIES),
    ("WisdomTree Emerging Markets Local Debt Fund", "WisdomTree Trust", FUND_SERIES),
    ("VanEck Long Muni ETF", "VanEck ETF Trust", FUND_SERIES),                                  # no fund itself: it issues many
    ("Invesco Investment Grade Defensive ETF", "Invesco Exchange-Traded Self-Indexed Fund Trust", FUND_SERIES),
    # … one note series of the bank
    ("ETRACS Alerian MLP Infrastructure ETN Series B", "UBS AG", DEBT),
    ("iPath S&P 500 Dynamic VIX Exchange-Traded Notes", "BARCLAYS PLC", DEBT),
    # … and the issuer itself, a fund too, in another spelling or under its old name
    ("SPDR S&P 500 ETF", "SPDR S&P 500 ETF TRUST", None),
    ("New American High Income Fund, Inc", "NEW AMERICA HIGH INCOME FUND INC", None),
    ("AllianzGI Diversified Income & Convertible Fund", "Virtus AllianzGI Diversified Income & Convertible Fund", None),
    ("Saba Capital Income & Opportunities Fund II", "TEMPLETON GLOBAL INCOME FUND", None),
    ("American Bank Note Holographics, Inc", "AMERICAN BANK NOTE HOLOGRAPHICS INC", None),
    ("CommScope Holding Company, Inc", "CommScope Holding Company, Inc.", None),
    (None, "iSHARES TRUST", None), ("", "iSHARES TRUST", None),
])
def test_what_a_cover_names_as_the_issuer(line, issuer, expected):
    assert of_the_line(line, [issuer]) == expected


def test_a_name_the_company_had_is_its_own():
    """Of all its names one is enough: the trust that was one fund is no trust of many."""
    line = "SPDR Gold Growth Fund"
    assert of_the_line(line, ["SPDR Trust"]) == FUND_SERIES
    assert of_the_line(line, ["SPDR Trust", "SPDR Gold Growth Fund"]) is None and of_the_line(line, []) is None


def test_notes_by_their_name():
    assert names_a_note("iPath S&P 500 Dynamic VIX ETN") and names_a_note("Barclays Exchange Traded Notes")
    assert not names_a_note("American Bank Note Holographics, Inc") and not names_a_note("Etnyre Corp")


def test_the_three_kinds():
    assert security_kind.KINDS == (FUND_SERIES, PREFERRED, DEBT)


class TestTheWriterAsksForTheIssuersNameOnlyForAFund:
    def _kind(self, title, name="iShares Trust"):
        from app.scraper.sec_writer import _security_kind
        with patch("app.db.arcadedb.run_sql", return_value=[{"name": name}] if name else []) as sql:
            return _security_kind(title, "lei:X"), sql

    def test_a_fund_title_is_read_beside_the_issuers_name(self):
        got, sql = self._kind("iShares Short-Term National Muni Bond ETF")
        assert got == FUND_SERIES
        assert sql.call_args.args[1] == {"id": "lei:X"}

    def test_and_is_the_issuers_own_shares_where_the_issuer_is_that_fund(self):
        assert self._kind("WisdomTree Bitcoin Fund", "WisdomTree Bitcoin Fund")[0] is None

    def test_an_issuer_not_on_the_graph_gives_no_verdict(self):
        assert self._kind("Exchange Traded Fund", None)[0] is None

    @pytest.mark.parametrize("title, expected", [
        ("Common Stock", None), (None, None), ("Preferred Shares", PREFERRED), ("Senior Notes due 2030", DEBT)])
    def test_every_other_title_asks_nothing(self, title, expected):
        got, sql = self._kind(title)
        assert got == expected
        sql.assert_not_called()
