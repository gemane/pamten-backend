"""When the shares a 13D/G statement is about ceased to exist (findings item 99).

Fixtures are the real EDGAR documents: Sprint's 25-NSE (2020-04-01, Common
Stock, 12d2-2(a)(3)) and its Form 15 (2020-04-13, common stock + notes, "one"
holder); Foundation Medicine's Form 15 ("Two"); Texaco's ("Fewer than 300");
WesBanco's (a preferred series only); PartnerRe's (2016, its caption
says "executive officers)"); a 12d2-2(b) delisting; Airspan's
warrants; a SPAC's units."""
import pathlib
from unittest.mock import patch

import pytest

from app.scraper import sec_class_end as ce

FIX = pathlib.Path(__file__).parent / "fixtures" / "class_end"


def _read(name):
    return (FIX / name).read_text()


class TestFields:
    def test_sprint_25nse_is_a_ceased_common_class(self):
        cls, rule = ce.form25_fields(_read("sprint_25nse_2020.xml"))
        assert (cls, rule) == ("Common Stock", "17 CFR 240.12d2-2(a)(3)")
        assert ce.is_equity_class(cls) and ce.class_ceased(rule)

    def test_a_delisting_for_the_listing_rules_is_no_end(self):
        cls, rule = ce.form25_fields(_read("rule_b_25nse.xml"))
        assert ce.is_equity_class(cls) and not ce.class_ceased(rule)

    @pytest.mark.parametrize("name", ["airspan_warrants_25nse_2023.xml", "spac_units_25nse.xml"])
    def test_warrants_and_spac_units_are_no_equity_class(self, name):
        cls, _ = ce.form25_fields(_read(name))
        assert not ce.is_equity_class(cls)

    def test_foundation_medicine_form15_two_holders_of_common(self):
        cls, holders = ce.form15_fields(_read("foundation_medicine_15_12b_2018.htm"))
        assert cls == "Common Stock, par value $0.01 per share"
        assert ce.is_equity_class(cls) and ce.few_holders(holders)

    def test_sprints_form15_names_the_common_stock_beside_its_notes(self):
        cls, holders = ce.form15_fields(_read("sprint_15_12b_notes_2020.htm"))
        assert cls.startswith("Sprint Corporation: Common Stock")
        assert ce.is_equity_class(cls) and ce.few_holders(holders)

    def test_partnerre_types_officers_for_offices(self):
        # findings item 206: "(Address … of registrant's principal executive
        # officers)" — the class kept the caption before the fix
        cls, holders = ce.form15_fields(_read("partnerre_15_12b_2016.htm"))
        assert cls == "Common Shares, $ 1.00 par value"
        assert ce.is_equity_class(cls) and ce.few_holders(holders)

    def test_texaco_fewer_than_300_is_going_dark_not_an_end(self):
        cls, holders = ce.form15_fields(_read("texaco_15_12b_2001.txt"))
        assert ce.is_equity_class(cls) and not ce.few_holders(holders)

    def test_wesbancos_preferred_series_is_no_equity_class(self):
        cls, holders = ce.form15_fields(_read("wesbanco_15_12g_preferred_2025.htm"))
        assert not ce.is_equity_class(cls) and ce.few_holders(holders)


@pytest.mark.parametrize("text, expected", [
    ("Common Stock, par value $0.01 per share", True),
    ("Class A Ordinary Shares, Warrants, Units", True),                      # a SPAC wound up: the shares too
    ("Common Stock, Warrant", True),
    ("American Depositary Shares, each representing two Class A ordinary shares", True),
    ("Common Units representing limited partner interests", True),
    ("Class A Ordinary Share", True),                                        # Perfect Corp's 25-NSE, singular
    ("Common Stock; Depositary Shares, each representing a 1/40th interest in a share of Preferred Stock", True),
    ("6.875% Notes due November 15, 2028 of Sprint Capital Corporation", False),
    ("9.75% Series A Fixed-to-Floating Rate Cumulative Redeemable Perpetual Preferred Units", False),
    ("Series A Preference Stock Purchase Rights", False),
    ("Warrants to Purchase Common Stock (expiring December 12, 2018)", False),
    ("Plan Interests under the Resource America, Inc. Investment Savings Plan", False),
    ("Guaranteed senior debt securities of Credit Suisse (USA), Inc.", False),
    ("", False), (None, False),
])
def test_is_equity_class(text, expected):
    assert ce.is_equity_class(text) is expected


@pytest.mark.parametrize("text, kind", [
    # the shares themselves, alone or first in a list (a Form 15 lists without separators)
    ("Common Stock", "equity"),
    ("Registered Shares", "equity"),                                         # TE Connectivity
    ("Limited Partner Units representing limited partnership interests", "equity"),   # Buckeye
    ("Common Shares of Beneficial Interest, 6.375% Senior Notes due 2050", "equity"),
    ("Common Stock and 7.625% Series A Cumulative Redeemable Preferred Stock", "equity"),         # Hatteras
    ("7.50% Series E Cumulative Redeemable Preferred Stock, Common Stock", "equity"),
    ("7.625% Series A Cumulative Redeemable Preferred Stock and Common Stock", "equity"),
    ("Common Stock, par value $0.01 per share Preferred Stock Purchase Rights 2.50% Convertible Senior Notes due 2027",
     "equity"),                                                              # GSI Commerce
    ("Common Stock, par value $0.0001 per share Warrants to purchase one share of common stock at an exercise "
     "price of $11.50", "equity"),                                           # EQRx
    ("Units, each comprised of one Class A ordinary share, par value $0.0001 per share, and one-half of one "
     "redeemable warrant  Class A ordinary shares, par value $0.0001 per share", "equity"),      # Learn CW: after its units
    ("Class A Ordinary Shares, par value $0.0001 per share Redeemable warrants, each whole warrant exercisable "
     "for one Class A ordinary share", "equity"),                            # Valor Latitude
    # findings item 246: each names the common stock, none is it
    ("Common Stock Purchase Rights", None),                                  # Southwest, Rogers, Trecora
    ("Common Stock Purchase Rights (Cusip 350060125) (1)", None),            # L.B. Foster
    ("6.375% Mandatory Convertible Preference Shares, Series A", None),      # Weyerhaeuser
    ("Depositary Shares Representing Interest in 5.25% Non-Cumulative Preferred Series E Shares", None),   # Arch
    ("Depositary Shares, Each Representing 1/4,000th Interest in a Share of Non-Cumulative Perpetual Preferred "
     "Stock, Series A", None),                                               # First Horizon
    ("Class A Warrants, each exercisable for one share of common stock, $0.01 par value, at an exercise price of "
     "$27.63 per share Class B Warrants, each exercisable for one share of common stock", None),  # Chesapeake
    ("Warrants, every 25 warrants will be exercisable for one share of Common Stock at an exercise price of "
     "$287.50 per share of Common Stock", None),                             # Doma
    ("Plan interests in the Century Aluminum 401(k) Plan (the \"Plan\") and Century Aluminum Company Common "
     "Stock, $0.01 par value per share, purchasable pursuant to the Plan", None),
    ("Units, each consisting of one Class A ordinary share and one-half of one redeemable warrant", None),
    # findings item 235: the receipt of the shares, not the shares
    ("American Depositary Shares, each representing one Ordinary Share", "receipt"),             # Teva
    ("American Depositary Shares", "receipt"),                               # Qunar
    ("American depositary shares (every two of which representing three Class A ordinary shares)", "receipt"),
    ("American Depositary Shares each representing one Share Shares par value CHF 0.04", "receipt"),   # Credit Suisse
    ("American Depositary Shares (Each representing 1/2 of a Preference Share)", None),          # Fresenius, 2013
    ("Class B Ordinary Shares, par value $0.001 per share American Depositary Shares, each representing three "
     "Class B Ordinary Shares", "equity"),                                   # Qunar's Form 15
])
def test_class_kind(text, kind):
    assert ce.class_kind(text) == kind


@pytest.mark.parametrize("text, expected", [
    ("as of the certification or notice date: one", True),
    ("as of the certification or notice date: Two Pursuant", True),
    ("as of the certification or notice date: -0- .", True),
    ("as of the certification or notice date:  None", True),
    ("as of the certification or notice date: 1* * On September 10", True),
    ("as of the certification or notice date: 2", True),
    ("as of the certification or notice date: 3", False),
    ("as of the certification or notice date: Fewer than 300.", False),
    ("as of the certification or notice date: approximately 150", False),
    ("", False), (None, False),
])
def test_few_holders(text, expected):
    assert ce.few_holders(text) is expected


@pytest.mark.parametrize("rule, expected", [
    ("17 CFR 240.12d2-2(a)(3)", True), ("17 CFR 240.12d2-2(a)(1)", True),
    ("17 CFR 240.12d2-2 (a)(2)", True), ("17 CFR 240.12d2-2(b)", False),
    ("17 CFR 240.12d2-2(c)", False), (None, False),
])
def test_class_ceased(rule, expected):
    assert ce.class_ceased(rule) is expected


def _subs(rows):
    """A submissions document from (form, date, accession, primary document) rows."""
    return {"filings": {"recent": {"form": [r[0] for r in rows], "filingDate": [r[1] for r in rows],
                                   "accessionNumber": [r[2] for r in rows],
                                   "primaryDocument": [r[3] for r in rows]}}}


SPRINT_25 = ("25-NSE", "2020-04-01", "0000876661-20-000282", "xslF25X02/primary_doc.xml")
SPRINT_15 = ("15-12B", "2020-04-13", "0001193125-20-105344", "d866456d1512b.htm")


#: accession folder → the fixture its form reads (a 25's primary_doc.xml, a 15's document)
DOCS = {"000087666120000282": "sprint_25nse_2020.xml", "000119312520105344": "sprint_15_12b_notes_2020.htm",
        "000000000000000001": "texaco_15_12b_2001.txt", "000000000000000002": "rule_b_25nse.xml",
        "000000000000000003": "airspan_warrants_25nse_2023.xml",
        "000000000000000004": "wesbanco_15_12g_preferred_2025.htm",
        "000087666126000744": "teva_ads_25nse_2026.xml"}


def _docs(url):
    folder = url.rsplit("/", 2)[-2]
    if folder in DOCS:
        return _read(DOCS[folder])
    raise AssertionError(f"unexpected request {url}")


class TestClassEnds:
    def _run(self, rows, said=None):
        """`said`: accession → what `statement_after` reads from that 13D/G; one
        not listed is unread, which counts by its filing date as it always did."""
        self.read = []

        def statement(cik, name, form, filed, accession):
            self.read.append(accession)
            return (said or {}).get(accession)
        with patch.object(ce.sec_client, "_get_text", side_effect=_docs) as get, \
             patch.object(ce, "statement_after", side_effect=statement):
            return ce.class_ends("0000101830", _subs(rows)), get

    def test_sprint_ends_on_its_25nse_then_its_form15(self):
        ends, get = self._run([("10-Q", "2020-02-01", "x-1", "q.htm"), SPRINT_15, SPRINT_25])
        assert [(e["date"], e["form"]) for e in ends] == [("2020-04-01", "25-NSE"), ("2020-04-13", "15-12B")]
        assert ends[0]["class"] == "Common Stock"
        assert ends[0]["url"] == ("https://www.sec.gov/Archives/edgar/data/101830/000087666120000282/"
                                  "0000876661-20-000282-index.htm")
        # the 25-NSE is read from its XML, not the rendered xsl path the list names
        assert any(c.args[0].endswith("/000087666120000282/primary_doc.xml") for c in get.call_args_list)

    @pytest.mark.parametrize("row", [
        ("15-12B", "2001-10-10", "0000000000-00-000001", "f.txt"),        # "fewer than 300": going dark
        ("25-NSE", "2019-01-30", "0000000000-00-000002", "x.xml"),        # 12d2-2(b): listing rules
        ("25-NSE", "2023-08-14", "0000000000-00-000003", "x.xml"),        # warrants
        ("15-12G", "2025-11-24", "0000000000-00-000004", "d.htm"),        # a preferred series, "None"
    ])
    def test_what_is_no_end(self, row):
        ends, get = self._run([row])
        assert ends == [] and get.call_count == 1

    TEVA_25 = ("25-NSE", "2026-09-14", "0000876661-26-000744", "xslF25X02/primary_doc.xml")
    #: a Form 15 that is no end of its own ("fewer than 300"): only its filing counts here
    FORM_15 = ("15-12B", "2026-09-25", "0000000000-00-000001", "f.txt")

    def test_a_receipt_programme_ending_is_no_end_of_the_shares(self):
        # findings item 235: Teva's ADSs were struck, the ordinary shares list on and
        # Teva reports on — Migdal's 13G on it was closed "class ended"
        ends, _ = self._run([("10-Q", "2026-11-05", "x-1", "q.htm"), self.TEVA_25])
        assert ends == []

    def test_receipts_end_the_shares_when_the_registrant_deregisters(self):
        # a take-private: the 25-NSE for the ADSs, the Form 15 ten days later (Youku, Qihoo)
        ends, _ = self._run([self.FORM_15, self.TEVA_25])
        assert [(e["date"], e["form"]) for e in ends] == [("2026-09-14", "25-NSE")]

    @pytest.mark.parametrize("day, ends_it", [("2026-10-14", True), ("2026-10-15", False),
                                              ("2026-08-15", True), ("2026-08-14", False)])
    def test_the_deregistration_counts_within_30_days(self, day, ends_it):
        ends, _ = self._run([("15-12B", day, "0000000000-00-000001", "f.txt"), self.TEVA_25])
        assert bool(ends) is ends_it

    def test_a_successor_issuer_within_30_days_is_no_end(self):
        ends, _ = self._run([SPRINT_25, ("8-K12B", "2020-04-20", "x-2", "k.htm")])
        assert ends == []

    def test_a_successor_issuer_long_after_is_another_matter(self):
        ends, _ = self._run([SPRINT_25, ("8-K12B", "2020-06-20", "x-2", "k.htm")])
        assert [e["date"] for e in ends] == ["2020-04-01"]

    def test_a_13dg_filed_after_the_grace_keeps_the_issuer_held(self):
        ends, _ = self._run([SPRINT_25, ("SCHEDULE 13G/A", "2021-05-15", "x-3", "g.htm")])
        assert ends == []

    @pytest.mark.parametrize("form, day", [("SC 13G/A", "2020-05-20"),       # an exit filing within 60 days
                                           ("SC 13D", "2019-12-01")])        # before the end
    def test_a_13dg_within_the_grace_or_before_does_not(self, form, day):
        ends, _ = self._run([SPRINT_25, (form, day, "x-3", "g.htm")])
        assert [e["date"] for e in ends] == ["2020-04-01"]

    @pytest.mark.parametrize("day, until", [
        ("2025-12-09", "2026-02-20"),     # Akero: the annual 13G/As of February are exits
        ("2020-04-01", "2021-02-20"),     # an end in spring: the next February
        ("2026-01-10", "2026-03-11"),     # 60 days reach past this February
        ("2026-02-20", "2027-02-20"),
    ])
    def test_the_grace_runs_to_the_next_february_20_at_least(self, day, until):
        assert ce._grace_until(day) == until

    def test_a_february_exit_after_a_december_end_is_an_exit(self):
        late = ("25-NSE", "2025-12-09", "0000876661-20-000282", "x.xml")
        ends, _ = self._run([late, ("SCHEDULE 13G/A", "2026-02-17", "x-3", "g.htm")])
        assert [e["date"] for e in ends] == ["2025-12-09"]
        ends, _ = self._run([late, ("SCHEDULE 13G/A", "2026-03-02", "x-3", "g.htm")])
        assert ends == []

    @pytest.mark.parametrize("form", ["SCHEDULE 13G", "SC 13D"])
    def test_a_new_statement_after_the_end_is_a_new_holder(self, form):
        ends, _ = self._run([SPRINT_25, (form, "2020-04-20", "x-3", "g.htm")])
        assert ends == []

    # -- a statement filed after the end is read before it counts (findings item 244)

    def test_a_first_statement_about_a_day_before_the_end_is_no_holder_after_it(self):
        # Semler Scientific: 25-NSE 2026-01-16; Weiss's first 13G, filed 2026-02-11, is about 2025-12-31
        ends, _ = self._run([SPRINT_25, ("SCHEDULE 13G", "2020-05-11", "x-3", "g.htm")],
                            said={"x-3": ("2019-12-31", True)})
        assert [e["date"] for e in ends] == ["2020-04-01"]

    def test_an_exit_filed_after_the_grace_is_still_an_exit(self):
        # … and its exit of 2026-05-11, past the grace, reports no position
        ends, _ = self._run([SPRINT_25, ("SCHEDULE 13G/A", "2021-05-15", "x-3", "g.htm")],
                            said={"x-3": (None, False)})
        assert [e["date"] for e in ends] == ["2020-04-01"]

    @pytest.mark.parametrize("said", [
        ("2020-06-30", True),       # a position as of a day after the end
        (None, True),               # no date of event read: the filing date speaks
        None,                       # not read at all
    ])
    def test_a_position_after_the_end_keeps_the_issuer_held(self, said):
        ends, _ = self._run([SPRINT_25, ("SCHEDULE 13G", "2020-08-10", "x-3", "g.htm")], said={"x-3": said})
        assert ends == []

    # -- a statement whose position was not read counts by its day (findings item 247)

    @pytest.mark.parametrize("event", ["2019-12-31", "2020-04-01"])
    def test_an_unread_position_about_a_day_up_to_the_end_is_no_proof(self, event):
        ends, _ = self._run([SPRINT_25, ("SC 13G", "2020-05-11", "x-3", "g.htm")], said={"x-3": (event, None)})
        assert [e["date"] for e in ends] == ["2020-04-01"]

    def test_an_unread_position_about_a_day_after_the_end_keeps_the_issuer_held(self):
        # Anaren: the cover's zero is not read (item 272) and it is about a day after the end
        ends, _ = self._run([SPRINT_25, ("SC 13G", "2020-08-10", "x-3", "g.htm")], said={"x-3": ("2020-06-30", None)})
        assert ends == []

    def test_the_company_s_own_statements_are_passed_over_for_an_older_proof(self):
        rows = [SPRINT_25, ("SC 13G/A", "2022-02-10", "x-own", "g.htm"), ("SC 13G", "2020-08-10", "x-3", "g.htm")]
        ends, _ = self._run(rows, said={"x-own": (None, False), "x-3": ("2020-06-30", True)})
        assert ends == []
        ends, _ = self._run(rows, said={"x-own": (None, False), "x-3": ("2019-12-31", True)})
        assert [e["date"] for e in ends] == ["2020-04-01"]

    def test_a_position_as_of_the_day_of_the_end_is_not_after_it(self):
        ends, _ = self._run([SPRINT_25, ("SC 13D", "2020-04-03", "x-3", "g.htm")], said={"x-3": ("2020-04-01", True)})
        assert [e["date"] for e in ends] == ["2020-04-01"]

    def test_the_newest_is_read_first_and_the_first_proof_ends_the_reading(self):
        rows = [SPRINT_25, ("SCHEDULE 13G", "2020-05-11", "x-old", "g.htm"),
                ("SCHEDULE 13G/A", "2022-02-10", "x-new", "g.htm"), ("SCHEDULE 13G/A", "2021-06-10", "x-mid", "g.htm")]
        ends, _ = self._run(rows, said={"x-new": (None, False), "x-mid": ("2021-05-31", True),
                                        "x-old": ("2019-12-31", True)})
        assert ends == [] and self.read == ["x-new", "x-mid"]

    def test_every_statement_is_read_when_none_proves_it(self):
        rows = [SPRINT_25, ("SCHEDULE 13G", "2020-05-11", "x-old", "g.htm"),
                ("SCHEDULE 13G/A", "2021-06-10", "x-new", "g.htm")]
        ends, _ = self._run(rows, said={"x-new": (None, False), "x-old": ("2019-12-31", True)})
        assert [e["date"] for e in ends] == ["2020-04-01"] and self.read == ["x-new", "x-old"]

    def test_an_amendment_within_the_grace_is_not_read(self):
        ends, _ = self._run([SPRINT_25, ("SC 13G/A", "2020-05-20", "x-3", "g.htm")], said={"x-3": ("2020-05-01", True)})
        assert [e["date"] for e in ends] == ["2020-04-01"] and self.read == []

    def test_a_statement_is_read_once_for_the_issuers_two_forms(self):
        ends, _ = self._run([SPRINT_15, SPRINT_25, ("SCHEDULE 13G", "2020-05-11", "x-3", "g.htm")],
                            said={"x-3": ("2019-12-31", True)})
        assert len(ends) == 2 and self.read == ["x-3"]

    def test_more_statements_than_are_read_keep_the_issuer_held(self):
        later = [("SCHEDULE 13G", f"2021-0{i}-10", f"x-{i}", "g.htm") for i in range(1, 9)]
        ends, _ = self._run([SPRINT_25, *later], said={f"x-{i}": (None, False) for i in range(1, 9)})
        assert ends == [] and len(self.read) == ce.SUBJECT_READ_MAX
        ends, _ = self._run([SPRINT_25, *later[:ce.SUBJECT_READ_MAX]],
                            said={f"x-{i}": (None, False) for i in range(1, 9)})
        assert [e["date"] for e in ends] == ["2020-04-01"]

    def test_the_issuers_own_statement_about_another_company_does_not_count(self):
        # the submissions list a company's own 13D/G beside those filed on it
        ends, _ = self._run([SPRINT_25, ("SCHEDULE 13G", "2021-05-11", "0000101830-21-000007", "g.htm")],
                            said={"0000101830-21-000007": ("2021-03-31", True)})
        assert [e["date"] for e in ends] == ["2020-04-01"] and self.read == []

    def test_a_form_that_is_no_end_reads_no_statement(self):
        ends, _ = self._run([("25-NSE", "2019-01-30", "0000000000-00-000002", "x.xml"),
                             ("SCHEDULE 13G", "2020-05-11", "x-3", "g.htm")], said={"x-3": ("2020-05-01", True)})
        assert ends == [] and self.read == []

    @pytest.mark.parametrize("form", ["N-CEN", "N-CSR", "NPORT-P", "485BPOS"])
    def test_a_fund_trust_is_skipped_without_a_request(self, form):
        with patch.object(ce.sec_client, "_get_text") as get:
            assert ce.class_ends("0001100663", _subs([SPRINT_25, (form, "2026-01-01", "x-4", "n.htm")])) == []
        get.assert_not_called()

    def test_an_issuer_filed_form_25_is_not_read(self):
        with patch.object(ce.sec_client, "_get_text") as get:
            assert ce.class_ends("1", _subs([("25", "2020-04-01", "0000000000-20-000009", "x.xml")])) == []
        get.assert_not_called()

    def test_an_unreadable_form_is_skipped(self):
        with patch.object(ce.sec_client, "_get_text", side_effect=RuntimeError("boom")):
            assert ce.class_ends("0000101830", _subs([SPRINT_25])) == []

    def test_no_filings_no_request(self):
        with patch.object(ce.sec_client, "_get_text") as get:
            assert ce.class_ends("1", _subs([])) == []
            assert ce.class_ends("1", {}) == []
        get.assert_not_called()

    def test_the_submissions_are_read_when_not_given(self):
        with patch.object(ce.sec_client, "_submissions", return_value=_subs([SPRINT_25])) as subs, \
             patch.object(ce.sec_client, "_get_text", side_effect=_docs):
            assert len(ce.class_ends("0000101830")) == 1
        subs.assert_called_once_with("0000101830")


class TestStatementAfter:
    """One 13D/G on the issuer, read as the issuer's scrape reads it (findings item 244)."""

    def _read(self, holdings=(), exits=(), error=None, aside=()):
        def fetch(name, cik, limit, entries, exits=None, set_aside=None):
            self.call = (name, cik, limit, entries)
            if error:
                raise error
            exits.extend(globals_exits)
            set_aside.extend(aside)
            return list(holdings)
        globals_exits = list(exits)
        with patch("app.scraper.sec_13dg.fetch_ownership_filings", side_effect=fetch):
            return ce.statement_after("0001554859", "Semler Scientific, Inc.", "SCHEDULE 13G", "2026-02-11",
                                      "0001357550-26-000004")

    def test_a_holding_gives_its_date_of_event(self):
        assert self._read(holdings=[{"event_date": "2025-12-31", "shares": 801086}]) == ("2025-12-31", True)
        name, cik, limit, entries = self.call
        assert (name, cik, limit) == ("Semler Scientific, Inc.", "0001554859", 1)
        assert entries == [{"index_url": ("https://www.sec.gov/Archives/edgar/data/1554859/000135755026000004/"
                                          "0001357550-26-000004-index.htm"),
                            "form_type": "SCHEDULE 13G", "file_date": "2026-02-11",
                            "accession": "0001357550-26-000004"}]

    def test_a_holding_without_a_date_of_event(self):
        assert self._read(holdings=[{"event_date": None}]) == (None, True)

    def test_an_exit_reports_no_position(self):
        assert self._read(exits=["Weiss Asset Management LP"]) == (None, False)

    def test_nothing_read_is_not_an_exit(self):
        assert self._read() is None

    def test_a_failed_reading_is_not_an_exit(self):
        assert self._read(error=RuntimeError("boom")) is None

    # -- a statement read and not used (findings item 247)

    @pytest.mark.parametrize("why", ["own", "other"])
    def test_a_statement_about_another_company_reports_no_position_here(self, why):
        # SINA's own 13G/A on Weibo, Activision Blizzard's on Playstudios
        assert self._read(aside=[{"why": why, "event_date": None}]) == (None, False)

    @pytest.mark.parametrize("why", ["unread", "name"])
    def test_an_unread_position_with_a_date_of_event_gives_the_day(self, why):
        # Apollo Education: First Pacific's cover, about 2016-12-31, gave no percentage;
        # Tessera Technologies: Renaissance's cover names the successor, Tessera Holding
        assert self._read(aside=[{"why": why, "event_date": "2016-12-31"}]) == ("2016-12-31", None)

    @pytest.mark.parametrize("why", ["unread", "name"])
    def test_an_unread_position_without_a_date_is_not_read(self, why):
        assert self._read(aside=[{"why": why, "event_date": None}]) is None

    def test_a_holding_or_an_exit_comes_before_what_was_set_aside(self):
        assert self._read(holdings=[{"event_date": "2025-12-31"}],
                          aside=[{"why": "own", "event_date": None}]) == ("2025-12-31", True)
        assert self._read(exits=["Weiss"], aside=[{"why": "unread", "event_date": "2025-12-31"}]) == (None, False)
