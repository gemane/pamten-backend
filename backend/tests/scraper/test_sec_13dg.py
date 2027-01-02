"""An issuer's 13D/G statements (app/scraper/sec_13dg.py): the scrape end to end, exits, the
newest denominator.

Part of test_sec_edgar.py until 2026-11-25, when sec_edgar.py was split into modules."""

import json

import pytest

from app.scraper import sec_13dg
from tests.scraper.filer_records import company, person
from tests.scraper.sec_statement_fakes import _fixture, _serve
from tests.scraper.test_total_on_paper import _Day


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    """What a statement stands for is measured from today."""
    monkeypatch.setattr(sec_13dg, "date", _Day)


class TestStructuredScrapeEndToEnd:
    """`fetch_ownership_filings` over the modern feed and the XML documents."""

    ATOM = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry><category term="SCHEDULE 13G"/><content type="text/xml">
        <filing-href>https://x.test/i.htm</filing-href>
        <filing-date>2026-04-29</filing-date>
        <accession-number>0002100119-26-000139</accession-number>
        <file-number>005-33632</file-number>
      </content></entry>
    </feed>"""
    XML_URL = ("https://www.sec.gov/Archives/edgar/data/320193/"
               "000210011926000139/primary_doc.xml")

    def test_a_modern_filing_is_read_from_xml_without_the_index_page(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_13dg_text, sec_client, sec_filer
        pages = {self.XML_URL: _fixture("13g_vanguard.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve(self.ATOM, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]), \
             patch.object(sec_13dg_text, "_fetch_filing_index") as index:
            res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert len(res) == 1
        assert res[0]["investor_name"] == "Vanguard Capital Management"
        assert res[0]["stake_percent"] == 7.48
        assert res[0]["is_individual"] is False          # IA is an entity
        assert res[0]["read_from"] == "field"            # named XML fields, not a regex
        index.assert_not_called(), "the XML path must not fetch the index page"

    def test_the_share_class_reaches_the_result(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        pages = {self.XML_URL: _fixture("13g_vanguard.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve(self.ATOM, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert res[0]["share_class"] == "Common Stock"

    def test_the_provenance_link_is_still_the_readable_index(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        pages = {self.XML_URL: _fixture("13g_vanguard.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve(self.ATOM, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert res[0]["source_url"].endswith("-index.htm")

    def test_the_other_group_members_come_back(self):
        # Wellington files for four entities; three are the group.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = self.ATOM.replace("0002100119-26-000139", "0000902219-26-000292")
        url = ("https://www.sec.gov/Archives/edgar/data/1120193/"
               "000090221926000292/primary_doc.xml")
        with patch.object(sec_client, "_get_text",
                          side_effect=_serve(atom, {url: _fixture("13ga_wellington.xml")})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]), \
             patch.object(sec_client, "_submissions", return_value={"name": "WELLINGTON MANAGEMENT GROUP LLP"}):
            res = sec_13dg.fetch_ownership_filings("Nasdaq, Inc.", "1120193")
        assert len(res) == 1
        assert res[0]["investor_name"].lower() == "wellington management group llp"
        assert res[0]["investor_cik"] == "0000902219"
        names = [g["name"] for g in res[0]["group_members"]]
        assert len(names) == 3
        assert "Wellington Management Company LLP" in names
        assert res[0]["investor_name"] not in names, "the filer is not its own group member"

    def test_a_modern_filing_whose_xml_is_missing_falls_back(self):
        # Coverage is not total even post-mandate; the HTML path must still run.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        html = ('<span class="companyName">Someone Corp (Filed by)</span>'
                '<a href="x">CIK=0000000123</a>'
                '<table><tr><td><a href="/Archives/edgar/data/1/d.htm">d</a></td>'
                '<td>SC 13G</td></tr></table>')
        doc = ("Apple Inc (Name of Issuer) Common Stock (Title of Class of Securities) "
               "PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11 6.0%")
        pages = {"https://x.test/i.htm": html,
                 "https://www.sec.gov/Archives/edgar/data/1/d.htm": doc}
        with patch.object(sec_client, "_get_text", side_effect=_serve(self.ATOM, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert len(res) == 1 and res[0]["stake_percent"] == 6.0
        # Pre-2024 filings have no XML, so the cover page is the only place the
        # class is stated — and it is stated on every one of them.
        assert res[0]["share_class"] == "Common Stock"

    def test_an_unverifiable_filing_is_dropped_not_admitted(self):
        # A modern index page offers no SC-13-typed .htm, so primary_url is
        # None and there is nothing to check the issuer against. Admitting it
        # is how the Eve Holding rows got in.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        html = ('<span class="companyName">Someone Corp (Filed by)</span>'
                '<a href="x">CIK=0000000123</a>'
                '<table><tr><td><a href="/Archives/edgar/data/1/x.htm">x</a></td>'
                '<td>EX-99</td></tr></table>')
        pages = {"https://x.test/i.htm": html}
        with patch.object(sec_client, "_get_text", side_effect=_serve(self.ATOM, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert res == []

    def test_a_dropped_filing_does_not_burn_the_investors_slot(self):
        # Two filings by one investor: the first names the wrong issuer, the
        # second is correct. Claiming the CIK before verification lost the good
        # one — and the wrong-issuer filing is the newer, so it is seen first.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13D"/><content type="text/xml">
            <filing-href>https://x.test/bad.htm</filing-href>
            <filing-date>2024-06-01</filing-date>
            <accession-number>0000000999-24-000001</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
          <entry><category term="SC 13D"/><content type="text/xml">
            <filing-href>https://x.test/good.htm</filing-href>
            <filing-date>2024-01-01</filing-date>
            <accession-number>0000000999-24-000002</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        idx = ('<span class="companyName">Acme Capital (Filed by)</span>'
               '<a href="x">CIK=0000000555</a>'
               '<table><tr><td><a href="/Archives/edgar/data/1/{d}.htm">d</a></td>'
               '<td>SC 13D</td></tr></table>')
        pages = {
            "https://x.test/bad.htm":  idx.format(d="bad"),
            "https://x.test/good.htm": idx.format(d="good"),
            "https://www.sec.gov/Archives/edgar/data/1/bad.htm":
                "Eve Holding, Inc. (Name of Issuer) PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11 83.0%",
            "https://www.sec.gov/Archives/edgar/data/1/good.htm":
                "Embraer S.A. (Name of Issuer) PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11 9.9%",
        }
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Embraer", "1355444")
        assert [r["stake_percent"] for r in res] == [9.9]

    def test_the_feed_asks_for_both_form_name_eras(self):
        # "SC 13" is a PREFIX match and the forms were renamed to "SCHEDULE 13G"
        # in Dec 2024 — asking for "SC 13" silently returned nothing newer than
        # early 2024. This is the one that made the scraper go blind.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client
        seen = {}

        def capture(url, params=None):
            if params:
                seen.update(params)
                return "<feed xmlns='http://www.w3.org/2005/Atom'></feed>"
            raise AssertionError("no document should be fetched")

        with patch.object(sec_client, "_get_text", side_effect=capture):
            sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert seen["type"] == "SC", f"feed asked for {seen['type']!r}"


class TestWhichStatementsAreAboutTheCompany:
    """The feed lists a company's statements about others beside the statements
    about it, and the subject's file number tells them apart. The accession
    number does not: Norman D. Schwartz's 13D/As on Bio-Rad go in through
    Bio-Rad's own account (0000012208-26-000073 and five more, findings item
    327), and a company's own about others through an agent's (item 485)."""

    BIO_RAD, NUMBER = "0000012208", "005-12345"

    def _atom(self, *entries):
        rows = "".join(
            f'<entry><category term="{form}"/><content type="text/xml">'
            f'<filing-href>https://x.test/{acc}.htm</filing-href><filing-date>{day}</filing-date>'
            f'<accession-number>{acc}</accession-number><file-number>{number}</file-number></content></entry>'
            for acc, form, day, number in entries)
        return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{rows}</feed>'

    #: accession number, form, day, file number
    FILED = (("0000012208-26-000073", "SCHEDULE 13D/A", "2026-12-16", NUMBER),      # Schwartz on Bio-Rad, through Bio-Rad's account
             ("0000012208-26-000011", "SCHEDULE 13D/A", "2026-02-12", ""),          # Bio-Rad's own statement about Sartorius
             ("0001193125-26-000012", "SCHEDULE 13D/A", "2026-01-12", ""),          # another of its own, through an agent
             ("0000940805-25-000007", "SCHEDULE 13D/A", "2025-10-30", NUMBER),      # Schwartz, through his own account
             ("0001193125-24-000001", "SC 13G", "2024-02-14", NUMBER))
    ABOUT = ["0000012208-26-000073", "0000940805-25-000007", "0001193125-24-000001"]

    def test_the_feed_gives_the_statements_that_carry_its_file_number(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client
        with patch.object(sec_client, "_get_text", return_value=self._atom(*self.FILED)) as asked:
            assert [e["accession"] for e in sec_13dg._ownership_feed_entries(self.BIO_RAD)] == self.ABOUT
        assert asked.call_count == 1, "the feed says it, nothing else is asked"

    def test_so_does_its_record(self):
        from app.scraper import sec_client
        other = (("0000012208-26-000070", "10-Q", "2026-11-02", "001-07928"), ("0000012208-26-000069", "SC TO-I", "2026-10-02", self.NUMBER),
                 ("0001193125-26-000009", "SC 13E3", "2026-09-02", self.NUMBER))
        columns = zip(*self.FILED, *other)
        recent = dict(zip(("accessionNumber", "form", "filingDate", "fileNumber"), map(list, columns)))
        got = sec_client.statements_about({"filings": {"recent": recent}})
        assert [r["accession"] for r in got] == self.ABOUT
        assert got[-1] == {"form": "SC 13G", "date": "2024-02-14", "accession": "0001193125-24-000001", "number": self.NUMBER}

    @pytest.mark.parametrize("record", [None, {}, {"filings": {}}, {"filings": {"recent": {}}}])
    def test_a_record_without_filings_gives_none(self, record):
        from app.scraper import sec_client
        assert sec_client.statements_about(record) == []


class TestAnExitIsNotAZeroPercentHolding:
    """The Vanguard Group's January-2026 realignment moved its holdings to
    subsidiaries that file separately, so its 13G/As report 0 in every power
    row. `fetch_filer_holdings` has always read a zero as an exit; this side
    wrote it as a live "owns 0.0%" edge — eighteen of them on the dev graph."""

    # Both real, both by The Vanguard Group (CIK 0000102909) about GCI Liberty:
    # 10.84% on 2026-01-07, then 0 in every power row on 2026-03-26.
    ZERO_XML = ("https://www.sec.gov/Archives/edgar/data/2057463/"
                "000010290926000394/primary_doc.xml")
    HELD_XML = ("https://www.sec.gov/Archives/edgar/data/2057463/"
                "000010290926000024/primary_doc.xml")

    def _atom(self, *entries: tuple[str, str]) -> str:
        rows = "".join(
            f'<entry><category term="SCHEDULE 13G/A"/><content type="text/xml">'
            f'<filing-href>https://x.test/{acc}.htm</filing-href>'
            f'<filing-date>{date}</filing-date>'
            f'<accession-number>{acc}</accession-number><file-number>005-00001</file-number>'
            f'</content></entry>' for acc, date in entries)
        return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{rows}</feed>'

    def test_a_zero_filing_writes_no_holding(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = self._atom(("0000102909-26-000394", "2026-03-26"))
        pages = {self.ZERO_XML: _fixture("13ga_vanguard_exit.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("GCI Liberty Inc", "0002057463")
        assert res == [], "a filer reporting nothing is not an owner of 0.0%"

    def test_an_older_holding_is_closed_with_the_exit_date(self):
        """The timeline: the position existed and then ended. Dropping the pair
        outright would lose that it was ever held."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = self._atom(("0000102909-26-000394", "2026-03-26"),   # the exit
                          ("0000102909-26-000024", "2026-01-07"))   # 10.84%
        pages = {self.ZERO_XML: _fixture("13ga_vanguard_exit.xml"),
                 self.HELD_XML: _fixture("13ga_vanguard_held.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("GCI Liberty Inc", "0002057463")
        assert len(res) == 1
        assert res[0]["stake_percent"] == 10.84
        # the day the position ended — the exit's date of event, 13 days
        # before it was filed on 2026-03-26
        assert res[0]["until"] == "2026-03-13"
        # the structured branch carries the cover's date of event too
        assert res[0]["event_date"] == "2025-12-31"

    def test_the_caller_is_told_who_left(self):
        """Findings item 116: the table pass reads only the statements filed
        since an issuer's ownership table, so the older holding an exit closes
        is never reached — it must still learn who reported no position."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = self._atom(("0000102909-26-000394", "2026-03-26"))
        pages = {self.ZERO_XML: _fixture("13ga_vanguard_exit.xml")}
        exits: list[str] = []
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("GCI Liberty Inc", "0002057463", exits=exits)
        assert res == [] and len(exits) == 1 and "vanguard" in exits[0].lower()

    def test_given_filings_are_read_instead_of_the_feed(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        entries = [{"index_url": "https://x.test/held.htm", "form_type": "SCHEDULE 13G/A",
                    "file_date": "2026-01-07", "accession": "0000102909-26-000024"}]
        pages = {self.HELD_XML: _fixture("13ga_vanguard_held.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve("no feed is asked for", pages)), \
             patch.object(sec_13dg, "_ownership_feed_entries") as feed, \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("GCI Liberty Inc", "0002057463", entries=entries)
        feed.assert_not_called()
        assert [r["stake_percent"] for r in res] == [10.84]

    def test_the_exit_is_scoped_to_the_cik_that_filed_it(self):
        """The realignment moved holdings from the parent to a subsidiary that
        files separately. The parent's zero must not suppress the subsidiary's
        real position — losing that would be worse than the 0% row was."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        apple_zero = ("https://www.sec.gov/Archives/edgar/data/320193/"
                      "000010290926000394/primary_doc.xml")
        atom = self._atom(("0000102909-26-000394", "2026-03-26"),      # parent, 0%
                          ("0002100119-26-000139", "2026-04-29"))      # subsidiary, 7.48%
        # The exit fixture names GCI Liberty, so serve it where the issuer
        # matches: this test is about CIK scoping, not issuer verification.
        pages = {apple_zero: _fixture("13ga_vanguard_exit.xml"),
                 ("https://www.sec.gov/Archives/edgar/data/320193/"
                  "000210011926000139/primary_doc.xml"): _fixture("13g_vanguard.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
        assert [(r["investor_name"], r["stake_percent"]) for r in res] == \
               [("Vanguard Capital Management", 7.48)]

    # ── an exit from another class, filed beside the statement (item 325) ──

    def _pair(self, exit_class, held_class, exit_day="2026-01-07", held_day="2026-01-07", **more):
        """The exit and the 10.84 % statement of one filer, each with its class
        title and filing day; the exit listed first, as the feed lists it."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = self._atom(("0000102909-26-000394", exit_day), ("0000102909-26-000024", held_day))

        def titled(name, title):
            return _fixture(name).replace("<securitiesClassTitle>Common Stock",
                                          f"<securitiesClassTitle>{title}")
        pages = {self.ZERO_XML: titled("13ga_vanguard_exit.xml", exit_class),
                 self.HELD_XML: titled("13ga_vanguard_held.xml", held_class)}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            return sec_13dg.fetch_ownership_filings("GCI Liberty Inc", "0002057463", **more)

    def test_an_exit_from_another_class_filed_the_same_day_ends_nothing(self):
        # John C. Malone on Liberty Media, 2026-11-05: 0 % of Series B beside 3.5 % of Series A
        exits, days = [], []
        res = self._pair("Series B common stock, par value $0.01 per share",
                         "Series A common stock, par value $0.01 per share", exits=exits, exit_days=days)
        assert [(r["stake_percent"], r["until"]) for r in res] == [(10.84, None)]
        assert exits == [] and days == [], "a holder of the other class has not left"

    def test_the_same_class_filed_the_same_day_is_an_exit(self):
        # Capital International on Astronics: a 13G and its exit amendment of one day
        exits = []
        res = self._pair("Common Stock", "Common Stock, par value $0.01 per share", exits=exits)
        assert res[0]["until"] == "2026-03-13" and len(exits) == 1

    def test_another_wording_on_a_later_day_is_an_exit(self):
        # Steadfast on Strive: the 13G says Class B, the exit amendment months later Class A —
        # one schedule across a merger; and "Common Stock" for "Class A Common Stock" at 21 issuers
        res = self._pair("Class A Common Stock", "Class B Common Stock", exit_day="2026-03-26")
        assert res[0]["until"] == "2026-03-13"

    def test_an_unnamed_class_tells_nothing_apart(self):
        assert self._pair("", "Series A common stock")[0]["until"] == "2026-03-13"

    # ── an exit another call read (findings item 328) ──

    def _held(self, *exits_read, **more):
        """The 10.84 % statement of 2026-01-07 alone, with the exits read elsewhere."""
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        entries = [{"index_url": "https://x.test/held.htm", "form_type": "SCHEDULE 13G/A",
                    "file_date": "2026-01-07", "accession": "0000102909-26-000024"}]
        pages = {self.HELD_XML: _fixture("13ga_vanguard_held.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve("no feed is asked for", pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            [res] = sec_13dg.fetch_ownership_filings("GCI Liberty Inc", "0002057463", entries=entries,
                                                     left_before=list(exits_read), **more)
        return res["until"]

    def _left(self, day="2026-06-05", filed="2026-08-20", cls=None, names=("Mithril LP", "THE VANGUARD GROUP INC")):
        from app.scraper.sec_13dg import _Exit
        return _Exit(day=day, filed=filed, share_class=cls, names=tuple(names))

    def test_an_exit_read_elsewhere_ends_the_statement_of_a_filer_it_names(self):
        assert self._held(self._left()) == "2026-06-05"
        assert self._held(self._left(day="2026-06-05"), self._left(day="2026-03-31")) == "2026-03-31", "the day it ended"

    def test_it_ends_nothing_else(self):
        assert self._held() is None
        assert self._held(self._left(names=("Mithril LP", "Vanguard Capital Management"))) is None, "another filer"
        assert self._held(self._left(filed="2026-01-07")) is None, "not filed after the statement"
        assert self._held(self._left(cls="Series B Preferred Stock")) is None, "about another class"
        assert self._held(self._left(cls="Common Stock, par value $0.01 per share")) == "2026-06-05"

    def test_the_exits_a_call_reads_are_handed_on_with_their_day(self):
        left = []
        self._pair("Common Stock", "Common Stock", exit_day="2026-03-26", left=left)
        assert [(e.day, e.filed, len(e.names)) for e in left] == [("2026-03-13", "2026-03-26", 1)]
        left = []
        self._pair("Series B common stock", "Series A common stock", left=left)
        assert left == [], "a holder of the other class has not left"

    def test_only_the_persons_at_zero_have_left(self):
        """ICONIQ's filer number at zero beside two dozen co-filers that still
        hold Procore: all of them were taken for gone."""
        from app.scraper.sec_13dg import _persons_at_zero, _Statement
        st = _Statement(names=["Gone LP", "Still Here LLC", "Rounded LP", "Also Gone"])
        xml = {"persons": [{"name": "Gone LP", "aggregate": 0, "percent": 0.0}, {"name": "Rounded LP", "aggregate": 12, "percent": 0.0},
                           {"name": "Still Here LLC", "aggregate": 100, "percent": 6.6},
                           {"name": "Also Gone", "aggregate": None, "percent": None}]}
        assert _persons_at_zero({"xml": xml, "investor_name": "Gone LP"}, st) == ["Gone LP", "Also Gone"]
        # a cover read as text has the filer's figures alone: its persons together, as ever
        assert _persons_at_zero({"xml": None, "investor_name": "Gone LP"}, st) == st.names
        assert _persons_at_zero({"xml": None, "investor_name": "Gone LP"}, _Statement()) == ["Gone LP"]

    def test_a_later_exit_still_ends_a_holding_an_exit_beside_it_did_not(self):
        from app.scraper.sec_13dg import _Exit, _another_schedule
        beside = _Exit(day="2026-11-04", filed="2026-11-05", share_class="Series B common stock", names=("John C. Malone",))
        later = _Exit(day="2027-02-01", filed="2027-02-03", share_class="Series A common stock", names=("John C. Malone",))
        assert _another_schedule(beside, "Series A common stock", "2026-11-05") is True
        assert _another_schedule(later, "Series A common stock", "2026-11-05") is False
        assert _another_schedule(beside, "Series B Common Stock, par value $0.01", "2026-11-05") is False

    def test_a_live_holding_carries_no_until(self):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = self._atom(("0000102909-26-000024", "2026-01-07"))
        pages = {self.HELD_XML: _fixture("13ga_vanguard_held.xml")}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("GCI Liberty Inc", "0002057463")
        assert res[0]["until"] is None

    def test_a_bloc_member_with_no_individual_stake_is_not_an_exit(self):
        """BRC can dispose of nothing alone — null stake beside a real 52.3%
        bloc. Reading that as "holds nothing" would delete the voting group the
        whole 13D model is built on."""
        from app.scraper.sec_13dg_text import _split_stake
        pct, voting = _split_stake({"sole_dispositive": 0, "shared_voting": 1_020_598_157},
                                   None, 52.3, in_group=True)
        assert pct is None and voting == 52.3


class TestFilerIsNotTheFirstBlock:
    """Findings item 21 (b): the filer's CIK goes with the filer's own block."""

    ATOM = TestStructuredScrapeEndToEnd.ATOM.replace("0002100119-26-000139", "0001193125-25-283610")
    URL = "https://www.sec.gov/Archives/edgar/data/1014473/000119312525283610/primary_doc.xml"

    def _run(self, filer_name):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        with patch.object(sec_client, "_get_text",
                          side_effect=_serve(self.ATOM, {self.URL: _fixture("13ga_berkshire_verisign.xml")})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]), \
             patch.object(sec_client, "_submissions", return_value={"name": filer_name}):
            return sec_13dg.fetch_ownership_filings("VeriSign, Inc.", "1014473")

    def test_berkshires_13g_is_berkshires_not_buffetts(self):
        res = self._run("BERKSHIRE HATHAWAY INC")
        assert len(res) == 1
        row = res[0]
        assert row["investor_name"] == "Berkshire Hathaway Inc."
        assert row["investor_cik"] == "0001067983"
        assert row["is_individual"] is None                # HC: the runner decides by the name
        members = {g["name"]: g["cik"] for g in row["group_members"]}
        assert members == {"Warren E. Buffett": None, "National Indemnity Company": None}

    def test_without_the_filers_name_nothing_is_written(self):
        assert self._run(None) == []


class TestNewestDenominator:
    """A stake is `shares / shares_outstanding`; only the count is the
    holder's. Bevco's last 13D/A on AB InBev (2020) says 102,862,718 of
    1,730,242,027 = 5.9%; the company's newest schedule (BRC, 2026) states
    1,972,133,054. The real figures from the three filings."""

    ORD = "Ordinary Shares, without nominal value"
    ORD_ADS = ("Ordinary Shares, without nominal value and American Depositary Shares, "
               "each of which represents one (1) Ordinary Share, without nominal value")

    def filings(self):
        return [
            {"investor_name": "Brc S.A R.L.", "file_date": "2026-05-15", "form_type": "SCHEDULE 13D/A",
             "stake_percent": None, "bloc_percent": 52.3, "shares": 769317631,
             "shares_outstanding": 1972133054, "share_class": self.ORD_ADS, "until": None,
             "total_stated": True},              # BRC's schedule writes the total (findings item 248)
            {"investor_name": "Altria Group, Inc.", "file_date": "2025-02-07", "form_type": "SCHEDULE 13D/A",
             "stake_percent": 8.0965, "bloc_percent": 51.9, "shares": 159121937,
             "shares_outstanding": 1965328900, "share_class": self.ORD, "until": None},
            # filed in March 2020, which is too long ago to speak for today: moved by two years
            {"investor_name": "Bevco Lux S.A.R.L.", "file_date": "2022-03-10", "form_type": "SC 13D/A",
             "stake_percent": 5.9, "bloc_percent": None, "shares": 102862718,
             "shares_outstanding": 1730242027, "share_class": self.ORD, "until": None},
        ]

    def test_the_class_key_sees_through_the_wording(self):
        from app.share_class import _class_key
        assert _class_key(self.ORD) == _class_key(self.ORD_ADS) == "common stock"
        assert _class_key("Common Stock, par value $0.001 per share") == "common stock"
        assert _class_key("Class A Common Stock") != _class_key("Class B Common Stock")
        assert _class_key(None) == ""

    @pytest.mark.parametrize("title, key", [
        # the par value in either order, with or without "per share" (findings item 242)
        ("Common Stock, $0.001 par value per share", "common stock"),
        ("Common Stock, par value $0.001 per share (the \"Shares\")", "common stock"),
        ("Common Stock, $.01 par value", "common stock"),
        ("COMMON STOCK, PAR VALUE $0.00125 PER SHARE", "common stock"),
        ("Common Stock, Par Value, $0.01 Per Share", "common stock"),
        ("Common Stock, par value of $0.001 per share", "common stock"),
        ("Common Stock, no par value per share", "common stock"),
        ("Class A Ordinary Shares, US$0.0001 par value per share", "class a stock"),
        ("Class A ordinary shares, par value US$0.0000001 per share", "class a stock"),
        ("Ordinary Shares, par value NIS 0.10 per share", "common stock"),
        ("Ordinary shares, par value Euro 0.20 per share", "common stock"),
        ("Ordinary Shares, nominal value 25p per share", "common stock"),
        ("Ordinary shares, nominal value €0.04 per share", "common stock"),
        ("Common Shares, without par value", "common stock"),
    ])
    def test_the_par_value_is_wording_in_either_order(self, title, key):
        from app.share_class import _class_key
        assert _class_key(title) == key

    @pytest.mark.parametrize("title, key", [
        # only the amount goes: a second security after it stays in the key
        ("Class A Common Stock, $0.01 par value per share Class B Common Stock, $0.01 par value per share",
         "class a common stock class b common stock"),
        ("Class A Ordinary Shares, par value US$0.0001 per share Class B Ordinary Shares",
         "class a common stock class b common stock"),
        ("Common Stock, par value $0.00001 per share, and Depositary Shares representing Preferred Stock",
         "common stock and depositary stock representing preferred stock"),
        # a number that is no par value belongs to the name
        ("8.0% Series A Cumulative Redeemable Preferred Stock", "8 0 series a cumulative redeemable preferred stock"),
        ("Series 2025 Preferred Shares", "series 2025 preferred stock"),
        ("Class B Common Stock, par value $1.00 per share", "class b stock"),
    ])
    def test_what_names_the_class_stays(self, title, key):
        from app.share_class import _class_key
        assert _class_key(title) == key

    @pytest.mark.parametrize("titles", [
        # the wordings dev's holders use for one class (findings item 324), each row one class
        ("Class A Common Stock", "Class A Stock", "Class A", "CLASS A COMMON STOCK", "Common Class A",
         "Class A Ordinary Shares", "Class A ordinary share", "Class A Common Shares",
         "Class A Common Stock, par value $0.00001 per share"),
        ("Class B Common Stock", "Class B Stock", "Common Stock, Class B", "Class B"),
        ("Common Stock", "Common Shares", "Common Stocks", "Ordinary Shares", "COMMON STOCK"),
        ("Preferred Stock", "Preferred Shares"),
        ("Class 1 Common Stock", "Class 1 Stock"),
    ])
    def test_the_words_for_the_shares_are_wording(self, titles):
        from app.share_class import _class_key
        assert len({_class_key(t) for t in titles}) == 1, {t: _class_key(t) for t in titles}

    def test_what_names_another_security_keeps_its_own_key(self):
        from app.share_class import _class_key
        titles = ["Common Stock", "Class A Common Stock", "Class B Common Stock", "Class A Preferred Stock",
                  "Preferred Stock", "Series A Preferred Stock", "Class A Units", "Class A-1 Common Stock",
                  "American Depositary Shares", "Class A Common Stock and Class B Common Stock",
                  "Class 2 Common Stock", "Warrants to purchase Class A Common Stock"]
        assert len({_class_key(t) for t in titles}) == len(titles), {t: _class_key(t) for t in titles}

    def test_a_total_reaches_the_holder_who_words_the_class_alone(self):
        # Amplitude (findings item 324): BlackRock covers "Class A Stock", FMR "CLASS A COMMON
        # STOCK" — one class, so the total FMR's newer statement writes is BlackRock's too
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        blackrock = {"investor_name": "BlackRock, Inc.", "investor_cik": "0002012383", "file_date": "2026-07-27",
                     "stake_percent": 7.6, "bloc_percent": None, "shares": 7935962,
                     "shares_outstanding": 104420553, "share_class": "Class A Stock", "until": None}
        fmr = {"investor_name": "FMR LLC", "investor_cik": "0000315066", "file_date": "2026-08-06",
               "stake_percent": 5.9, "bloc_percent": None, "shares": 5979436, "total_stated": True,
               "shares_outstanding": 101261624, "share_class": "CLASS A COMMON STOCK", "until": None}
        _restate_against_newest_denominator([blackrock, fmr])
        assert blackrock["denominator_date"] == "2026-08-06" and blackrock["shares_outstanding"] == 101261624
        assert blackrock["filed_stake_percent"] == 7.6 and blackrock["stake_percent"] == pytest.approx(7.837, abs=0.001)
        assert fmr["denominator_date"] is None

    def test_a_total_reaches_every_spelling_of_its_class(self):
        # Semler Scientific (findings item 242): Weiss's 13G of February 2026 wrote the par
        # value before the words, and its total reached nobody else's count
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = [
            {"investor_name": "Weiss Asset Management LP", "file_date": "2026-02-11", "form_type": "SCHEDULE 13G",
             "stake_percent": 5.2, "shares": 801086, "shares_outstanding": 15405500,
             "share_class": "Common Stock, $0.001 par value per share", "until": None, "total_stated": True},
            {"investor_name": "Citadel Securities GP LLC", "file_date": "2025-08-14", "form_type": "SCHEDULE 13G",
             "stake_percent": 5.1, "shares": 697427, "shares_outstanding": 13675039,
             "share_class": 'Common Stock, par value $0.001 per share (the "Shares")', "until": None},
            {"investor_name": "BlackRock, Inc.", "file_date": "2025-10-17", "form_type": "SCHEDULE 13G",
             "stake_percent": 5.8, "shares": 858705, "shares_outstanding": 14816885,
             "share_class": "Common Stock", "until": None},
            {"investor_name": "Somebody Else", "file_date": "2025-10-01", "form_type": "SCHEDULE 13G",
             "stake_percent": 5.8, "shares": 858705, "shares_outstanding": 14816885,
             "share_class": "Class B Common Stock, $0.001 par value per share", "until": None},
        ]
        _restate_against_newest_denominator(fs)
        weiss, citadel, blackrock, other = fs
        assert citadel["stake_percent"] == pytest.approx(4.5271, abs=0.001)   # 697,427 / 15,405,500
        assert citadel["denominator_date"] == "2026-02-11" and citadel["filed_stake_percent"] == 5.1
        assert blackrock["stake_percent"] == pytest.approx(5.574, abs=0.001)
        assert blackrock["shares_outstanding"] == 15405500
        assert weiss["stake_percent"] == 5.2 and weiss["denominator_date"] is None
        assert other["stake_percent"] == 5.8 and other["denominator_date"] is None   # another class

    def test_older_counts_are_divided_by_the_newest_total(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.filings()
        _restate_against_newest_denominator(fs)
        brc, altria, bevco = fs
        assert bevco["stake_percent"] == pytest.approx(5.216, abs=0.001)    # 102,862,718 / 1,972,133,054
        assert bevco["shares_outstanding"] == 1972133054
        assert bevco["denominator_date"] == "2026-05-15"
        assert bevco["ownership_type"] == "minority"
        assert bevco["filed_stake_percent"] == 5.9                          # what it filed stays known (item 213)
        assert "filed_stake_percent" not in brc
        assert altria["stake_percent"] == pytest.approx(8.0685, abs=0.001)
        assert altria["bloc_percent"] == 51.9                           # the bloc is the bloc
        # the newest filing is its own denominator; a bloc-only row has no stake to restate
        assert brc["stake_percent"] is None and brc["denominator_date"] is None

    @pytest.mark.parametrize("says", [{"file_date": "2020-03-10"},            # as Bevco did: a 13D speaks for five years
                                      {"final_report": "2022-03-08"},         # … and a last report for no longer than its day
                                      {"form_type": "SC 13G/A", "file_date": "2023-02-10"}])
    def test_a_statement_that_speaks_for_today_no_more_says_what_it_said(self, says):
        fs = self.filings()
        fs[2].update(says)
        sec_13dg._restate_against_newest_denominator(fs)
        assert fs[2]["stake_percent"] == 5.9 and fs[2]["shares_outstanding"] == 1730242027
        assert fs[2]["denominator_date"] is None and "filed_stake_percent" not in fs[2]
        assert fs[1]["denominator_date"] == "2026-05-15"                      # the others are divided as ever

    def test_its_total_is_still_the_class_s(self):
        """The newest statement gives the total, whether it is its holder's last or not."""
        fs = self.filings()
        fs[0].update(stake_percent=4.9, shares=96_634_520, bloc_percent=None, final_report="2026-05-13")
        sec_13dg._restate_against_newest_denominator(fs)
        assert fs[0]["stake_percent"] == 4.9 and fs[2]["shares_outstanding"] == 1972133054

    def test_what_is_left_alone(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.filings()
        fs[2]["share_class"] = "Class B Common Stock"                         # another class
        fs[1]["until"] = "2025-06-01"                                         # an ended holding
        _restate_against_newest_denominator(fs)
        assert fs[2]["stake_percent"] == 5.9 and fs[2]["denominator_date"] is None
        assert fs[1]["stake_percent"] == 8.0965 and fs[1]["denominator_date"] is None

    def test_not_across_a_split(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.filings()
        fs[0]["shares_outstanding"] = 1730242027 * 3                         # a 3-for-1 split since 2020
        fs[1]["shares_outstanding"] = 1730242027 * 3
        _restate_against_newest_denominator(fs)
        assert fs[2]["stake_percent"] == 5.9 and fs[2]["denominator_date"] is None

    def test_a_same_day_or_equal_total_changes_nothing(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.filings()
        fs[2]["file_date"] = "2026-05-15"
        _restate_against_newest_denominator(fs)
        assert fs[2]["stake_percent"] == 5.9
        fs = self.filings()
        fs[2]["shares_outstanding"] = 1972133054
        _restate_against_newest_denominator(fs)
        assert fs[2]["stake_percent"] == 5.9 and fs[2]["denominator_date"] is None

    def test_the_newest_total_wins_whatever_the_order(self):
        # EDGAR lists newest first, but nothing should depend on that
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = list(reversed(self.filings()))
        _restate_against_newest_denominator(fs)
        bevco = next(f for f in fs if f["investor_name"].startswith("Bevco"))
        assert bevco["denominator_date"] == "2026-05-15"
        assert bevco["shares_outstanding"] == 1972133054


class TestRestatementNeedsACountThatIsTheStake:
    def test_a_count_that_is_not_the_filed_stake_is_not_divided_again(self):
        # the old SoftBank row: 3.3 % filed, a count that is 0.02 % of its total
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = [{"investor_name": "Newer Filer", "file_date": "2026-05-15", "stake_percent": 6.0,
               "shares": 1_200_000_000, "shares_outstanding": 20_000_000_000, "total_stated": True,
               "share_class": "Ordinary shares", "until": None, "form_type": "SCHEDULE 13G"},
              {"investor_name": "Softbank Group Corp", "file_date": "2025-05-15", "stake_percent": 3.3,
               "shares": 3_788_048, "shares_outstanding": 19_114_858_909,
               "share_class": "Ordinary shares", "until": None, "form_type": "SCHEDULE 13G/A"}]
        _restate_against_newest_denominator(fs)
        assert fs[1]["stake_percent"] == 3.3 and fs[1]["denominator_date"] is None
        # the same row with its whole holding is restated
        fs[1]["shares"] = 630_790_344
        _restate_against_newest_denominator(fs)
        assert fs[1]["stake_percent"] == pytest.approx(3.154, abs=0.001)
        assert fs[1]["denominator_date"] == "2026-05-15"

    @pytest.mark.parametrize("today, stake", [(95_000_000, 94.2666), (80_000_000, 72.9)])
    def test_more_shares_than_there_are_today_are_no_part_of_them(self, today, stake):
        # the count of a report of 2023, of 122.8 million shares then: no percentage of 80 million, and not none either
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = [{"investor_name": "Newer Filer", "file_date": "2026-08-17", "stake_percent": 6.0, "shares": today * 0.06,
               "shares_outstanding": today, "total_stated": True, "share_class": "Class A", "until": None, "form_type": "SCHEDULE 13G"},
              {"investor_name": "Occidental", "file_date": "2023-06-20", "stake_percent": 72.9, "shares": 89_553_242,
               "shares_outstanding": 122_843_953, "total_stated": True, "share_class": "Class A", "until": None, "form_type": "SC 13D"}]
        _restate_against_newest_denominator(fs)
        assert fs[1]["stake_percent"] == pytest.approx(stake, abs=0.001)
        assert fs[1]["denominator_date"] == (None if stake == 72.9 else "2026-08-17")

    def test_rounding_in_the_filed_percentage_is_no_mismatch(self):
        # Bevco: 102,862,718 / 1,730,242,027 = 5.945 %, filed as "5.9"
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = [{"investor_name": "New", "file_date": "2026-05-15", "stake_percent": None,
               "bloc_percent": 52.3, "shares": 1, "shares_outstanding": 1972133054, "total_stated": True,
               "share_class": "Ordinary Shares", "until": None, "form_type": "SCHEDULE 13D/A"},
              {"investor_name": "Bevco", "file_date": "2022-03-10", "stake_percent": 5.9,     # 2020, moved as above
               "shares": 102862718, "shares_outstanding": 1730242027,
               "share_class": "Ordinary Shares", "until": None, "form_type": "SC 13D/A"}]
        _restate_against_newest_denominator(fs)
        assert fs[1]["denominator_date"] == "2026-05-15"

    def test_an_html_group_member_keeps_the_bloc_rule(self):
        # Two cover pages on a 13D = a bloc: the member's shared rows are the
        # group's, so its count is its sole row, not sole + shared.
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="SC 13D/A"/><content type="text/xml">
            <filing-href>https://x.test/i.htm</filing-href>
            <filing-date>2019-03-01</filing-date>
            <accession-number>0000000000-19-000001</accession-number>
            <file-number>005-00001</file-number>
          </content></entry>
        </feed>"""
        index = ('<span class="companyName">Member Holdings (Filed by)</span> '
                 '<a href="x">CIK=0000000111</a>'
                 '<table><tr><td><a href="/Archives/edgar/data/1/d.htm">doc</a>'
                 '</td><td>SC 13D/A</td></tr></table>')
        page = ("Name of Reporting Persons {n} Sole Voting Power 0 Shared Voting Power 900,000 "
                "Sole Dispositive Power 100,000 Shared Dispositive Power 50,000 "
                "Aggregate Amount Beneficially Owned 900,000 "
                "Percent of Class Represented by Amount in Row 11 9.0% ")
        doc = ("Example Issuer Inc (Name of Issuer) based on a total of 10,000,000 shares issued "
               "and outstanding. " + page.format(n="Member Holdings") + page.format(n="Other Member"))
        pages = {None: atom, "https://x.test/i.htm": index,
                 "https://www.sec.gov/Archives/edgar/data/1/d.htm": doc}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Example Issuer Inc", "0000000222")
        assert res and res[0]["shares"] == 100_000


class TestAnUnreadCoverIsNotAnExit:
    """`not pct` read "the parser found nothing" as "the holder holds
    nothing", and closed live holdings on that filing's date."""

    @staticmethod
    def _run(docs: dict, entries: list[tuple[str, str, str]]):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        rows = "".join(
            f'<entry><category term="{form}"/><content type="text/xml">'
            f'<filing-href>https://x.test/{acc}.htm</filing-href>'
            f'<filing-date>{date}</filing-date><accession-number>{acc}</accession-number><file-number>005-00001</file-number>'
            f'</content></entry>' for acc, date, form in entries)
        atom = f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{rows}</feed>'
        pages = {None: atom}
        for acc, (doc, _) in docs.items():
            pages[f"https://x.test/{acc}.htm"] = (
                '<span class="companyName">Holder Fund LP (Filed by)</span> '
                '<a href="x">CIK=0000000777</a><table><tr><td>'
                f'<a href="/Archives/edgar/data/1/{acc}.htm">doc</a></td><td>SC 13G</td></tr></table>')
            pages[f"https://www.sec.gov/Archives/edgar/data/1/{acc}.htm"] = doc
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            return sec_13dg.fetch_ownership_filings("Example Issuer Inc", "0000000222")

    COVER = ("Example Issuer Inc (Name of Issuer) {date} (Date of Event Which Requires Filing "
             "of this Statement) Name of Reporting Persons Holder Fund LP "
             "Sole Voting Power 0 Shared Voting Power 0 Sole Dispositive Power {n} "
             "Shared Dispositive Power 0 {pct}")

    def test_a_cover_without_a_percentage_falls_back_to_the_older_filing(self):
        newest = self.COVER.format(date="March 1, 2026", n="600,000", pct="(no percent row here)")
        older = self.COVER.format(date="March 1, 2025", n="600,000",
                                  pct="Percent of Class Represented by Amount in Row 11 6.0%")
        res = self._run({"a2": (newest, 0), "a1": (older, 0)},
                        [("a2", "2026-03-05", "SC 13G/A"), ("a1", "2025-03-05", "SC 13G/A")])
        assert len(res) == 1 and res[0]["stake_percent"] == 6.0
        assert res[0]["until"] is None, "an unread cover closed a live holding"

    def test_a_stated_zero_is_still_an_exit_dated_by_the_oldest_zero(self):
        z2 = self.COVER.format(date="June 30, 2026", n="0",
                               pct="Percent of Class Represented by Amount in Row 11 0%")
        z1 = self.COVER.format(date="March 31, 2026", n="0",
                               pct="Percent of Class Represented by Amount in Row 11 0.0%")
        held = self.COVER.format(date="December 31, 2025", n="600,000",
                                 pct="Percent of Class Represented by Amount in Row 11 6.0%")
        res = self._run({"z2": (z2, 0), "z1": (z1, 0), "h": (held, 0)},
                        [("z2", "2026-07-10", "SC 13G/A"), ("z1", "2026-04-10", "SC 13G/A"),
                         ("h", "2026-01-10", "SC 13G/A")])
        assert len(res) == 1 and res[0]["stake_percent"] == 6.0
        assert res[0]["until"] == "2026-03-31"     # the first zero's date of event, not the later repeat

    # -- what was read and not used is told to the caller that asks (findings item 247)

    @staticmethod
    def _aside(cover: str, filer_cik: str = "0000000777"):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        index = ('<span class="companyName">Holder Fund LP (Filed by)</span> '
                 f'<a href="x">CIK={filer_cik}</a><table><tr><td>'
                 '<a href="/Archives/edgar/data/1/a1.htm">doc</a></td><td>SC 13G</td></tr></table>')
        pages = {"https://x.test/a1.htm": index, "https://www.sec.gov/Archives/edgar/data/1/a1.htm": cover}
        entry = {"index_url": "https://x.test/a1.htm", "form_type": "SC 13G", "file_date": "2026-03-05",
                 "accession": "a1"}
        aside, exits = [], []
        with patch.object(sec_client, "_get_text", side_effect=lambda url, *a, **k: pages[url]), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            res = sec_13dg.fetch_ownership_filings("Example Issuer Inc", "0000000222", limit=1, entries=[entry],
                                                   exits=exits, set_aside=aside)
        return res, exits, aside

    def test_an_unread_cover_is_set_aside_with_its_date_of_event(self):
        res, exits, aside = self._aside(self.COVER.format(date="December 31, 2025", n="600,000",
                                                          pct="(no percent row here)"))
        assert (res, exits) == ([], [])
        assert aside == [{"why": "unread", "event_date": "2025-12-31"}]

    def test_a_cover_naming_another_issuer_is_set_aside_with_its_date_of_event(self):
        cover = self.COVER.format(date="November 3, 2025", n="600,000",
                                  pct="Percent of Class Represented by Amount in Row 11 6.0%")
        res, exits, aside = self._aside(cover.replace("Example Issuer Inc", "Successor Holding Corporation"))
        assert (res, exits) == ([], [])
        assert aside == [{"why": "name", "event_date": "2025-11-03"}]

    def test_the_company_s_own_statement_is_set_aside_as_its_own(self):
        # SINA's 13G/A on Weibo stands in SINA's list of statements: SINA filed it
        cover = self.COVER.format(date="December 31, 2025", n="600,000",
                                  pct="Percent of Class Represented by Amount in Row 11 36.2%")
        res, exits, aside = self._aside(cover.replace("Example Issuer Inc", "Other Company Corp"),
                                        filer_cik="0000000222")
        assert (res, exits) == ([], [])
        assert aside == [{"why": "own", "event_date": None}]

    def test_a_structured_statement_on_another_issuer_s_cik_is_set_aside_as_another_s(self, monkeypatch):
        from app.scraper import sec_13dg, sec_13dg_xml, sec_filer
        xml = {"issuer_cik": "0000000999", "issuer_name": "Other Company Corp", "issuer_cusip": None,
               "class_title": "Common Stock", "event_date": "2026-05-01", "signatures": [], "schedule": "13G",
               "raw_text": "", "final_report": None, "comment_text": "", "filer_cik": "0000000777",
               "persons": [{"name": "Holder Fund LP", "cik": "0000000777", "sole_voting": 600_000,
                            "shared_voting": 0, "sole_dispositive": 600_000, "shared_dispositive": 0,
                            "aggregate": 600_000, "percent": 6.0, "type_code": "IA"}]}
        monkeypatch.setattr(sec_13dg_xml, "_fetch_13dg_xml", lambda cik, accession: xml)
        monkeypatch.setattr(sec_filer, "fetch_former_names", lambda cik: [])
        monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda cik: "Holder Fund LP")
        aside = []
        entry = {"index_url": "https://x.test/a1.htm", "form_type": "SCHEDULE 13G", "file_date": "2026-05-10",
                 "accession": "0000000777-26-000001"}
        assert sec_13dg.fetch_ownership_filings("Example Issuer Inc", "0000000222", limit=1, entries=[entry],
                                                set_aside=aside) == []
        assert aside == [{"why": "other", "event_date": None}]

    def test_a_statement_that_is_used_or_an_exit_is_not_set_aside(self):
        held = self.COVER.format(date="December 31, 2025", n="600,000",
                                 pct="Percent of Class Represented by Amount in Row 11 6.0%")
        res, exits, aside = self._aside(held)
        assert len(res) == 1 and aside == []
        zero = self.COVER.format(date="December 31, 2025", n="0",
                                 pct="Percent of Class Represented by Amount in Row 11 0%")
        res, exits, aside = self._aside(zero)
        assert res == [] and exits and aside == []

    def test_the_filer_side_skips_an_unread_percentage(self):
        from unittest.mock import patch
        from app.scraper import sec_holdings
        filings = [{"form": "SCHEDULE 13G/A", "accession": "a-2", "date": "2026-05-01"},
                   {"form": "SCHEDULE 13G", "accession": "a-1", "date": "2025-05-01"}]
        parsed = {"a-2": {"subject_cik": "0000000222", "subject_name": "Example", "percent": None,
                          "accession": "a-2", "event_date": "2026-03-31", "read_from": "field"},
                  "a-1": {"subject_cik": "0000000222", "subject_name": "Example", "percent": 6.0,
                          "stake": 6.0, "voting": None, "accession": "a-1", "event_date": "2025-03-31", "read_from": "field"}}
        with patch.object(sec_holdings, "_iter_filing_pages", return_value=iter([filings])), \
             patch.object(sec_holdings, "_parse_holding_filing", side_effect=lambda c, a, n=None: parsed[a]):
            rows = sec_holdings.fetch_filer_holdings("0000000777")
        assert len(rows) == 1 and rows[0]["stake_percent"] == 6.0 and rows[0]["until"] is None
        assert (rows[0]["since"], rows[0]["since_basis"]) == ("2025-03-31", None)


NGP = ("(1) Represents 9,631,441 shares of Class A common stock of the Issuer issuable in exchange for of an equivalent "
       "number of Common Units of INR Holdings held by the Reporting Persons on a one-for-one basis. (2) Calculated "
       "assuming 24,868,941 shares of Class A common stock outstanding based upon (i) 15,237,500 shares of Class A "
       "common stock outstanding as of February 3, 2025, as reported in the Issuer's Final Prospectus, as increased by "
       "(ii) 9,631,441 shares of Class A common stock issuable in respect of an equivalent number of Common Units.")
RBC = ("Row 13: Based on information about outstanding shares as of May 6, 2025 disclosed in the Issuer's Quarterly "
       "Report on Form 10-Q. The percent of class assumes conversion of all of the Reporting Person's Class V-3 common "
       "stock and Class V-1 common stock into Class A common stock, resulting in a total of 274,727,498 shares.")
OVERBROOK = ("Each share of Class B common stock is convertible into a share of common stock at any time at the option "
             "of the holder. Row 13: Based on 66,398,273 shares of common stock issued and outstanding as of November "
             "28, 2025, as set forth in the Issuer's Quarterly Report on Form 10-Q.")


class TestAPercentThatAssumesTheFilersOwnConversion:
    """Findings item 169: the total behind such a percent is the class plus what
    this filer alone may still acquire. It is no class total, and a newer class
    total is not one to divide the filer's count by."""

    @pytest.mark.parametrize("text", [
        NGP, RBC,
        "calculated using the outstanding shares of Class A Common Stock only (assuming full conversion of the shares "
        "of Class B Common Stock held of record by Mr. Biswas)",
        "owns 9.4% of the outstanding shares of Class A Common Stock (assuming exercise of all outstanding stock options)",
        "calculated on 27,088,601 shares of Common Stock, being 27,074,586 shares reported in the Form 10-K as increased by "
        "14,015 shares underlying the warrants",
        "based on 105,410,089 shares of Common Stock outstanding, which is the sum of (i) 102,659,057 shares outstanding "
        "as of May 15, 2026 and (ii) 2,751,032 shares issuable upon exercise of warrants held by the Reporting Persons",
    ])
    def test_said_in_words(self, text):
        from app.scraper.sec_13dg_text import assumes_own_conversion
        assert assumes_own_conversion(text) is True

    @pytest.mark.parametrize("text", [
        None, "",
        "Based on 1,972,133,054 shares issued and outstanding as of March 31, 2026.",
        "This Schedule 13G includes securities held by Vanguard funds over which Vanguard Capital Management LLC "
        "exercises dispositive power.",
        # what it does NOT count: nothing is assumed converted
        "This total excludes 2,900,662 shares of Common Stock issuable upon the conversion of Series C Preferred Stock, "
        "which are not convertible within 60 days. Based on 38,242,757 outstanding as of May 5, 2026, assuming that the "
        "underwriters do not exercise their option.",
        "Each share of Class B common stock is convertible into a share of common stock at any time.",
    ])
    def test_what_assumes_nothing(self, text):
        from app.scraper.sec_13dg_text import assumes_own_conversion
        assert assumes_own_conversion(text) is False

    def test_shown_by_the_arithmetic_where_the_words_name_only_the_class_total(self):
        from app.scraper.sec_13dg_text import assumes_own_conversion
        # Overbrook235 on Dick's: 12,056,390 Class B, "15.39 %" — of 66,398,273 + its own, not of 66,398,273 (18.2 %)
        assert assumes_own_conversion(OVERBROOK, 12056390, 15.39) is True
        assert assumes_own_conversion(OVERBROOK, 12230377, 15.61) is True       # Colombo: a few shares of his own beside
        assert assumes_own_conversion(OVERBROOK, 12056390, 18.16) is False      # a percent of the class as it stands
        assert assumes_own_conversion(OVERBROOK, 12056390, 16.0) is False       # neither: not explained, not assumed
        # a small holder is the same percent either way: the arithmetic says nothing
        assert assumes_own_conversion(OVERBROOK, 1000000, 1.5) is False
        assert assumes_own_conversion(OVERBROOK, None, 15.39) is False
        assert assumes_own_conversion(OVERBROOK, 12056390, None) is False

    def _filings(self):
        common = {"form_type": "SCHEDULE 13G", "bloc_percent": None, "share_class": "Class A Common Stock", "until": None}
        return [
            {**common, "investor_name": "American Century", "file_date": "2026-08-14", "stake_percent": 11.4,
             "shares": 2138714, "shares_outstanding": 18760649, "total_stated": True},
            {**common, "investor_name": "Ngp Xi Us Holdings, L.P.", "file_date": "2025-03-14", "stake_percent": 38.7,
             "shares": 9631441, "shares_outstanding": 24868941, "own_conversion": True},
            {**common, "investor_name": "Westwood", "file_date": "2025-04-07", "stake_percent": 13.46,
             "shares": 2050941, "shares_outstanding": 15237500},
        ]

    def test_it_is_not_divided_by_the_class_total(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self._filings()
        _restate_against_newest_denominator(fs)
        ngp, westwood = fs[1], fs[2]
        assert (ngp["stake_percent"], ngp["shares_outstanding"], ngp["denominator_date"]) == (38.7, 24868941, None)   # not 51.3 %
        assert westwood["stake_percent"] == pytest.approx(10.932, abs=0.001) and westwood["denominator_date"] == "2026-08-14"

    def test_its_total_is_nobody_elses_denominator(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self._filings()
        fs[1]["file_date"] = "2026-09-01"            # the newest statement of the class is the one with its own units in
        _restate_against_newest_denominator(fs)
        assert fs[2]["shares_outstanding"] == 18760649 and fs[2]["denominator_date"] == "2026-08-14"
        assert fs[0]["stake_percent"] == 11.4 and fs[0]["denominator_date"] is None


def test_a_structured_statement_says_that_it_assumes_its_own_conversion():
    """NGP's 13G on Infinity Natural Resources, as filed (accession 0000950170-25-039546):
    38.7 %, and the mark the restatement reads."""
    from unittest.mock import patch
    from app.scraper import sec_13dg, sec_client, sec_filer
    atom = TestStructuredScrapeEndToEnd.ATOM.replace("0002100119-26-000139", "0000950170-25-039546").replace("2026-04-29", "2025-03-14")
    url = "https://www.sec.gov/Archives/edgar/data/2029118/000095017025039546/primary_doc.xml"
    with patch.object(sec_client, "_get_text", side_effect=_serve(atom, {url: _fixture("13g_ngp_inr.xml")})), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_client, "_submissions", return_value={"name": "NGP XI US Holdings, L.P."}):
        res = sec_13dg.fetch_ownership_filings("Infinity Natural Resources, Inc.", "2029118")
    assert len(res) == 1
    assert (res[0]["stake_percent"], res[0]["shares"], res[0]["own_conversion"]) == (38.7, 9631441, True)


def test_a_plain_statement_assumes_nothing():
    from unittest.mock import patch
    from app.scraper import sec_13dg, sec_client, sec_filer
    pages = {TestStructuredScrapeEndToEnd.XML_URL: _fixture("13g_vanguard.xml")}
    with patch.object(sec_client, "_get_text", side_effect=_serve(TestStructuredScrapeEndToEnd.ATOM, pages)), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]):
        res = sec_13dg.fetch_ownership_filings("Apple Inc", "0000320193")
    assert res[0]["own_conversion"] is False


class TestAPersonIsNamedAsTheNameIsSpoken:
    """findings item 184: EDGAR's record names a person surname first, both
    readers handed that on, and 70 of dev's 169 13D/G persons read "Icahn
    Carl C"."""

    @staticmethod
    def _shown(name, *, names=(), signatures=(), individual=True, xml=False, record=None, monkeypatch=None):
        from app.scraper import sec_13dg, sec_filer
        asked = []
        if monkeypatch:
            monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda cik: asked.append(cik) or record)
        st = sec_13dg._Statement(is_individual=individual, names=list(names), signatures=list(signatures))
        inv = {"investor_name": name, "investor_cik": "0000921669", "xml": {"persons": []} if xml else None}
        return sec_13dg._shown_name(inv, st), asked

    def test_the_cover_pages_spelling_is_taken(self):
        shown, _ = self._shown("ICAHN CARL C", names=["Carl C. Icahn", "Icahn Capital LP"])
        assert shown == "Carl C. Icahn"

    @pytest.mark.parametrize("name, kw, basis", [
        # findings item 238: how the name was got goes with it
        ("ICAHN CARL C", {"names": ["Carl C. Icahn", "Icahn Capital LP"]}, "document"),
        ("ICAHN CARL C", {}, "record"),                                  # the record, turned
        ("Icahn Capital LP", {"individual": False}, None),               # a company's name is not graded
    ])
    def test_the_name_says_how_it_was_got(self, name, kw, basis):
        from app.scraper import sec_13dg
        st = sec_13dg._Statement(is_individual=kw.get("individual", True), names=list(kw.get("names", [])), signatures=[])
        inv = {"investor_name": name, "investor_cik": "0000921669", "xml": None}
        assert sec_13dg._shown_name_and_basis(inv, st)[1] == basis

    @pytest.mark.parametrize("name, record, graded", [
        # findings item 399: a structured schedule's name field, against EDGAR's record of the filer
        ("Carlos Slim Helu", "SLIM HELU CARLOS", ("Carlos Slim Helu", "typed")),     # typed as it is spoken
        ("SLIM HELU CARLOS", "SLIM HELU CARLOS", ("Helu Carlos Slim", "record")),    # the record, turned on a guess
        ("Carlos Slim Helu", "SLIM CARLOS", ("Carlos Slim Helu", None)),             # other words: no order to read
        ("Carlos Slim Helu", None, ("Carlos Slim Helu", None)),                      # no record to compare with
    ])
    def test_a_name_typed_as_it_is_spoken_is_graded_as_typed(self, monkeypatch, name, record, graded):
        from app.scraper import sec_13dg, sec_filer
        monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda cik: record)
        st = sec_13dg._Statement(is_individual=True, names=[name], signatures=[])
        inv = {"investor_name": name, "investor_cik": "0000921669", "xml": {"persons": []}}
        assert sec_13dg._shown_name_and_basis(inv, st) == graded

    def test_a_person_in_capitals_is_cased_as_a_person(self):
        # findings item 223: a company's rule kept "XI" as a numeral
        shown, _ = self._shown("XI JINPING")
        assert shown == "Jinping Xi"
        shown, _ = self._shown("XI JINPING", names=["JINPING XI"])      # the cover's spelling, in capitals too
        assert shown == "Jinping Xi"

    def test_the_cover_is_evidence_even_when_item_8_was_not_read(self):
        shown, _ = self._shown("Diller Barry", names=["Barry Diller"], individual=None)
        assert shown == "Barry Diller"

    def test_a_cover_that_drops_an_initial_does_not_cost_the_initial(self):
        # the initial tells a father from his son
        shown, _ = self._shown("Evans Craig E", names=["Craig Evans", "Julia Song"], individual=None)
        assert shown == "Craig E Evans"

    def test_an_unread_cover_is_the_filers_name_over_again_and_says_nothing(self):
        # `_read_cover` leaves st.names as [the filer] — that is no spelling
        shown, _ = self._shown("YANG JERRY", names=["YANG JERRY"])
        assert shown == "Jerry Yang"

    def test_without_a_spelling_the_records_order_is_turned(self):
        shown, _ = self._shown("LORBERBAUM JEFFREY S")
        assert shown == "Jeffrey S Lorberbaum"

    def test_nothing_is_turned_on_a_guess_about_what_the_filer_is(self):
        shown, _ = self._shown("FRENCH CHRISTOPHER E", individual=None)
        assert shown == "French Christopher E"

    @pytest.mark.parametrize("name, individual", [
        ("VANGUARD GROUP INC", False), ("Carmignac Gestion", False),
        # Item 8 misread: a legal form is a company whatever the code says
        ("PRICE T ROWE ASSOCIATES INC", True),
    ])
    def test_a_company_keeps_its_name(self, name, individual):
        from app.scraper.sec_lookup import holder_display_name
        shown, _ = self._shown(name, names=["Somebody Else"], individual=individual)
        assert shown == holder_display_name(name)

    def test_a_filer_item_8_calls_no_individual_is_not_renamed(self):
        # the cover's other spelling is not asked at all
        shown, _ = self._shown("ROBOTTI ROBERT", names=["Robert Robotti"], individual=False)
        assert shown == "Robotti Robert"

    def test_a_structured_schedules_signature_is_taken(self, monkeypatch):
        shown, asked = self._shown("Von Ahn Luis", names=["Von Ahn Luis"], signatures=["Luis von Ahn"],
                                   xml=True, monkeypatch=monkeypatch)
        assert shown == "Luis von Ahn" and asked == []

    def test_a_title_and_a_degree_are_left_out(self, monkeypatch):
        """Findings item 354: whichever place of the filing gives the name."""
        shown, _ = self._shown("MURPHY-CHUTORIAN DOUGLAS", names=["Douglas Murphy-Chutorian, M.D"])
        assert shown == "Douglas Murphy-Chutorian"
        shown, _ = self._shown("Athena Countouriotis, M.D.", signatures=["Athena Countouriotis, M.D."], xml=True,
                               record="Countouriotis Athena", monkeypatch=monkeypatch)
        assert shown == "Athena Countouriotis"
        shown, _ = self._shown("Healy James I", signatures=["Dr. James I. Healy"], xml=True, monkeypatch=monkeypatch)
        assert shown == "James I. Healy"
        shown, _ = self._shown("Dr. Pepper Snapple Holdings", individual=False)
        assert shown == "Dr. Pepper Snapple Holdings"

    def test_a_name_field_in_the_records_order_is_turned(self, monkeypatch):
        # signed by an attorney, or with the name field repeated
        shown, asked = self._shown("Zhang Xiaofan", names=["Zhang Xiaofan"], signatures=["Zhang Xiaofan"],
                                   xml=True, record="Zhang Xiaofan", monkeypatch=monkeypatch)
        assert shown == "Xiaofan Zhang" and asked == ["0000921669"]
        shown, _ = self._shown("COOPERMAN LEON G", signatures=["Edward Levy"], xml=True,
                               record="COOPERMAN LEON G", monkeypatch=monkeypatch)
        assert shown == "Leon G Cooperman"

    @pytest.mark.parametrize("record", ["HELU CARLOS SLIM", None])
    def test_a_name_the_filer_typed_as_it_is_spoken_stays(self, monkeypatch, record):
        # not the record's order — or no record to compare with
        shown, _ = self._shown("Carlos Slim Helu", names=["Carlos Slim Helu"], xml=True,
                               record=record, monkeypatch=monkeypatch)
        assert shown == "Carlos Slim Helu"

    def test_the_holding_carries_the_shown_name(self):
        from app.scraper import sec_13dg
        st = sec_13dg._Statement(is_individual=True, names=["Carl C. Icahn"])
        inv = {"investor_name": "ICAHN CARL C", "investor_cik": "0000921669", "xml": None,
               "form_type": "SC 13D", "file_date": "2008-01-01"}
        holding = sec_13dg._holding(inv, st, None, None, None)
        assert holding["investor_name"] == "Carl C. Icahn"
        assert holding["investor_name_basis"] == "document"              # for the person's writer (item 238)

    @pytest.mark.parametrize("name, cover, stated, record, shown", [
        # findings item 381: Dave Inc.'s founder types "OO" on a Schedule 13D, and stood as a company, surname first
        ("Chitrakar Paras", "Paras Chitrakar", False, person("Chitrakar Paras"), ("Paras Chitrakar", "document", True)),
        ("Chitrakar Paras", "Paras Chitrakar", False, company("Chitrakar Paras"), ("Chitrakar Paras", None, False)),
        # somebody called Bank, who says they are a human being
        ("BANK JANE M", "Jane M. Bank", True, person("BANK JANE M"), ("Jane M. Bank", "document", True)),
        ("BANK JANE M", "Jane M. Bank", True, company("BANK JANE M"), ("Bank Jane M", None, True)),
        # nobody asks about a name that is no person's
        ("EXAMPLE CAPITAL LLC", "Example Capital LLC", False, None, ("Example Capital LLC", None, False)),
        ("EXAMPLE CAPITAL LLC", "Example Capital LLC", None, None, ("Example Capital LLC", None, None)),
        ("DOE JANE M", "Jane M. Doe", True, None, ("Jane M. Doe", "document", True)),
    ])
    def test_who_a_record_shows_to_be_a_person_is_named_as_one(self, monkeypatch, name, cover, stated, record, shown):
        from app.scraper import sec_13dg, sec_client
        monkeypatch.setattr(sec_client, "_submissions", lambda cik: record or pytest.fail("the record was asked for"))
        st = sec_13dg._Statement(is_individual=stated, names=[cover])
        holding = sec_13dg._holding({"investor_name": name, "investor_cik": "0001903923", "xml": None,
                                     "form_type": "SC 13D", "file_date": "2022-01-26"}, st, None, None, None)
        assert (holding["investor_name"], holding["investor_name_basis"], holding["is_individual"]) == shown


class TestATaggedRecordIsNotTurned:
    """findings item 189: 'SANDS RICHARD ET AL' is the number Richard Sands
    files his family's joint 13Ds under (Constellation Brands, 13D/A
    0001193125-23-143646); its cover page is his, Item 8 says IN, and the
    record was turned with the tag inside it. 'AMERICA MOVIL SAB DE CV/'
    (13D/A 0000903423-07-000149) was read with the Slim family's IN."""

    _shown = staticmethod(TestAPersonIsNamedAsTheNameIsSpoken._shown)

    @pytest.mark.parametrize("record, names, shown", [
        ("SANDS RICHARD ET AL", ["Richard Sands", "Robert Sands", "Abigail Bennett"], "Sands Richard Et Al"),
        ("AMERICA MOVIL SAB DE CV/", [], "America Movil Sab De Cv/"),
        ("Smith John Et Al.", [], "Smith John Et Al."),
        ("SMITH JOHN /FA/", ["John Smith"], "Smith John /Fa/"),
    ])
    def test_the_record_stays_as_edgar_writes_it(self, record, names, shown):
        assert self._shown(record, names=names or [record])[0] == shown

    def test_a_structured_filer_is_not_even_asked_about(self, monkeypatch):
        shown, asked = self._shown("Sands Richard Et Al", xml=True, record="SANDS RICHARD ET AL",
                                   monkeypatch=monkeypatch)
        assert shown == "Sands Richard Et Al" and asked == []

    @pytest.mark.parametrize("record, shown", [
        ("TIMKEN WARD J JR", "Ward J Timken Jr"),          # a suffix is part of the name
        ("Sandal Peter", "Peter Sandal"),                  # "al" inside a word
        ("ALVAREZ ET", "Et Alvarez"),                      # not the tag: no "AL" after it
        ("BARNET AL", "Al Barnet"),                        # a surname ending in "et"
    ])
    def test_a_name_without_a_tag_is_turned_as_before(self, record, shown):
        assert self._shown(record, names=[record])[0] == shown

    def test_a_co_filers_block_with_a_tag_stays(self, monkeypatch):
        named = TestACoFilerIsNamedAsTheNameIsSpoken._named
        assert named(monkeypatch, "Sands Richard Et Al", record="SANDS RICHARD ET AL") == ("Sands Richard Et Al", [])
        assert named(monkeypatch, "Smith John /FA/", record="SMITH JOHN /FA/") == ("Smith John /FA/", [])

    @pytest.mark.parametrize("name, tagged", [
        ("SANDS RICHARD ET AL", True), ("Tudor Investment Corp Et Al", True), ("X ET  AL.", True),
        ("BAMCO INC /NY/", True), ("YACKTMAN ASSET MANAGEMENT CO/IL", True),
        ("ET AL HOLDINGS", False), ("Icahn Carl C", False), ("sands richard et al", True), ("Metal Al", False), ("", False), (None, False),
    ])
    def test_the_tags(self, name, tagged):
        from app.scraper.sec_lookup import is_tagged_record
        assert is_tagged_record(name) is tagged


class TestACoFilerIsNamedAsTheNameIsSpoken:
    """findings item 187: a co-filer's block of a structured schedule is often
    filled with EDGAR's record name, surname first — 25 of the 103 blocks with
    a CIK behind dev's groups."""

    @staticmethod
    def _named(monkeypatch, name, *, cik="0001234567", code="IN", record=None, listed=True):
        from app.scraper import sec_13dg, sec_filer, sec_names
        asked = []
        monkeypatch.setattr(sec_names, "lists_exactly", lambda n: listed)
        monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda c: asked.append(c) or record)
        return sec_13dg._member_name({"name": name, "cik": cik, "type_code": code}), asked

    def test_a_block_in_the_records_order_is_turned(self, monkeypatch):
        named, asked = self._named(monkeypatch, "Feld Peter A", cik="1234567", record="FELD PETER A")
        assert named == "Peter A Feld" and asked == ["0001234567"]

    def test_without_a_name_list_the_record_is_still_asked(self, monkeypatch):
        named, _ = self._named(monkeypatch, "BIGLARI, SARDAR", record="BIGLARI, SARDAR", listed=None)
        assert named == "SARDAR BIGLARI"

    def test_a_name_typed_as_spoken_is_not_in_the_list_and_costs_no_request(self, monkeypatch):
        named, asked = self._named(monkeypatch, "Peter A. Feld", record="FELD PETER A", listed=False)
        assert named == "Peter A. Feld" and asked == []

    @pytest.mark.parametrize("record", ["FELD PETER A", "SMITH JEFFREY C", None])
    def test_a_name_not_in_its_records_order_stays(self, monkeypatch, record):
        # typed as spoken though somebody else is listed so; another filer's
        # CIK on the block; a record that could not be read
        named, _ = self._named(monkeypatch, "Peter A Feld", record=record)
        assert named == "Peter A Feld"

    # ── the record spells a word otherwise: the name list decides (findings item 229) ──

    def _respelt(self, monkeypatch, name, record, listed):
        from app.scraper import sec_13dg, sec_filer, sec_names
        monkeypatch.setattr(sec_names, "lists_exactly", lambda n: n.upper() in listed)
        monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda c: record)
        return sec_13dg._member_name({"name": name, "cik": "0001378544", "type_code": "IN"})

    def test_a_block_spelt_otherwise_than_its_record_is_turned_by_the_name_list(self, monkeypatch):
        # the list holds the block's spelling too (a former record), and not its counterpart
        named = self._respelt(monkeypatch, "Shcherbakov Eugene A", "SCHERBAKOV EUGENE A",
                              {"SHCHERBAKOV EUGENE A", "SCHERBAKOV EUGENE A"})
        assert named == "Eugene A Shcherbakov"

    def test_spelt_otherwise_and_listed_both_ways_it_stays(self, monkeypatch):
        named = self._respelt(monkeypatch, "Nelson Peltz", "PELTZ NELSON W", {"NELSON PELTZ", "PELTZ NELSON"})
        assert named == "Nelson Peltz"

    def test_spelt_otherwise_and_no_record_it_stays(self, monkeypatch):
        named = self._respelt(monkeypatch, "Shcherbakov Eugene A", None, {"SHCHERBAKOV EUGENE A"})
        assert named == "Shcherbakov Eugene A"

    @pytest.mark.parametrize("name, cik, code", [
        ("Starboard Value LP", "0001234567", "PN"),    # not an individual
        ("Feld Peter A", "0001234567", None),          # Item 8 not stated
        ("Feld Peter A Trust", "0001234567", "IN"),    # a legal form, whatever the code says
    ])
    def test_nobody_else_is_asked_about(self, monkeypatch, name, cik, code):
        named, asked = self._named(monkeypatch, name, cik=cik, code=code, record=name)
        assert named == name and asked == []

    # ── a block without a CIK: the name list alone decides (findings item 226) ──

    #: EDGAR's list, as far as these names go
    LISTED = {"DONDERO NANCY MARIE", "ELLIS THOMAS B", "NELSON PELTZ", "PELTZ NELSON", "BIGLARI, SARDAR",
              "SMITH JOHN TRUST", "CHER"}

    def _without_cik(self, monkeypatch, name, *, code="IN", listed=LISTED):
        from app.scraper import sec_13dg, sec_filer, sec_names
        asked = []
        monkeypatch.setattr(sec_names, "lists_exactly",
                            lambda n: None if listed is None else n.upper() in listed)
        monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda c: asked.append(c) or "X")
        named = sec_13dg._member_name({"name": name, "cik": None, "type_code": code})
        assert asked == []                                   # there is no record to read
        return named

    @pytest.mark.parametrize("typed, named", [
        # listed word for word, and not with its last word first: a record's order
        ("DONDERO NANCY MARIE", "NANCY MARIE DONDERO"),      # the casing is `shown_member_name`'s
        ("Ellis Thomas B", "Thomas B Ellis"),
        ("BIGLARI, SARDAR", "SARDAR BIGLARI"),
        # not in the list: typed as spoken
        ("Jorge Paulo Lemann", "Jorge Paulo Lemann"),
        ("NANCY MARIE DONDERO", "NANCY MARIE DONDERO"),
        # EDGAR lists both orders: nothing says which this is
        ("Nelson Peltz", "Nelson Peltz"),
        ("Peltz Nelson", "Peltz Nelson"),
        # one word has no order
        ("Cher", "Cher"),
        ("", ""),
    ])
    def test_a_block_without_a_cik_is_turned_on_the_name_lists_word(self, monkeypatch, typed, named):
        assert self._without_cik(monkeypatch, typed) == named

    def test_without_a_cik_and_without_a_list_the_name_stays(self, monkeypatch):
        assert self._without_cik(monkeypatch, "DONDERO NANCY MARIE", listed=None) == "DONDERO NANCY MARIE"

    @pytest.mark.parametrize("name, code", [("DONDERO NANCY MARIE", "CO"), ("DONDERO NANCY MARIE", None),
                                            ("SMITH JOHN TRUST", "IN")])
    def test_without_a_cik_only_a_person_is_turned(self, monkeypatch, name, code):
        assert self._without_cik(monkeypatch, name, code=code) == name

    @pytest.mark.parametrize("name, cik, record, listed, code, graded", [
        # findings item 399: whose name stays is decided by how each was got
        ("Feld Peter A", "1234567", "FELD PETER A", True, "IN", ("Peter A Feld", "record")),    # turned on a guess
        ("Peter A. Feld", "1234567", None, False, "IN", ("Peter A. Feld", "typed")),            # in no list of EDGAR's
        ("Peter A Feld", "1234567", "FELD PETER A", True, "IN", ("Peter A Feld", "typed")),     # the record's words, not its order
        ("Peter A Feld", "1234567", "FELD PETER A", None, "IN", ("Peter A Feld", "typed")),
        ("Jorge Paulo Lemann", None, None, False, "IN", ("Jorge Paulo Lemann", "typed")),
        # nothing says in which order these are
        ("Nelson Peltz", None, None, True, "IN", ("Nelson Peltz", None)),
        ("Nelson Peltz", "1234567", None, True, "IN", ("Nelson Peltz", None)),
        ("Eugene A Shcherbakov", "1234567", "SCHERBAKOV EUGENE A", True, "IN", ("Eugene A Shcherbakov", None)),
        ("Jorge Paulo Lemann", None, None, None, "IN", ("Jorge Paulo Lemann", None)),
        # not a person's, or nobody says it is
        ("Starboard Value LP", "1234567", None, False, "PN", ("Starboard Value LP", None)),
        ("Feld Family Trust", None, None, False, "IN", ("Feld Family Trust", None)),
        ("Peter A. Feld", "1234567", None, False, None, ("Peter A. Feld", None)),
    ])
    def test_the_name_says_how_it_was_got(self, monkeypatch, name, cik, record, listed, code, graded):
        from app.scraper import sec_13dg, sec_filer, sec_names
        monkeypatch.setattr(sec_names, "lists_exactly", lambda n: listed)
        monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda c: record)
        assert sec_13dg._member_name_and_basis({"name": name, "cik": cik, "type_code": code}) == graded

    @pytest.mark.parametrize("name, record, shown", [
        # findings item 381: an entity's code on a human being's block
        ("JOHN FICHTHORN", person("FICHTHORN JOHN"), ("John Fichthorn", "typed", "IN")),
        ("JOHN FICHTHORN", company("FICHTHORN JOHN"), ("JOHN FICHTHORN", None, "IA")),
        ("LINK CO", company("LINK CO"), ("LINK CO", None, "IA")),
    ])
    def test_a_block_with_an_entitys_code_is_a_persons_by_its_record(self, monkeypatch, name, record, shown):
        from app.scraper import sec_13dg, sec_client, sec_names
        monkeypatch.setattr(sec_names, "lists_exactly", lambda n: False)
        monkeypatch.setattr(sec_client, "_submissions", lambda cik: record)
        block = {"name": name, "cik": "0001411509", "type_code": "IA", "aggregate": 5, "percent": 1.0}
        member = sec_13dg._group_member(block)
        assert (member["name"], member["name_basis"], member["type_code"]) == shown
        # beside a joint 13G's filer: the name as shown, the code as stated
        schedule = {"schedule": "13G", "persons": [{"name": "Example LP", "aggregate": 9}, block]}
        [row] = sec_13dg.co_filers_of_schedule(schedule, schedule["persons"][0])
        assert (row["name"], row["type"]) == (shown[0], "IA")

    @pytest.mark.parametrize("cik", [None, "", "N/A", "00001411509123"])
    def test_a_block_without_a_number_asks_for_no_record(self, monkeypatch, cik):
        from app.scraper import sec_13dg, sec_client
        monkeypatch.setattr(sec_client, "_submissions", lambda c: pytest.fail(f"the record of {c!r} was asked for"))
        assert sec_13dg._type_code({"name": "JOHN FICHTHORN", "cik": cik, "type_code": "IA"}) == "IA"

    def test_a_turned_block_without_a_cik_is_the_records_too(self, monkeypatch):
        from app.scraper import sec_13dg, sec_names
        monkeypatch.setattr(sec_names, "lists_exactly", lambda n: n.upper() in self.LISTED)
        assert sec_13dg._member_name_and_basis({"name": "DONDERO NANCY MARIE", "cik": None, "type_code": "IN"}) == (
            "NANCY MARIE DONDERO", "record")

    def test_the_statements_members_carry_the_name(self, monkeypatch):
        from app.scraper import sec_13dg, sec_13dg_xml, sec_filer, sec_names
        xml = sec_13dg_xml._parse_13dg_xml(_fixture("13d_tactical.xml"))
        filer, member = xml["persons"]
        member["cik"] = "0001999999"
        monkeypatch.setattr(sec_names, "lists_exactly", lambda n: True)
        monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda c: "PARMAR JUSTUS")
        member["name"] = "Parmar Justus"
        st = sec_13dg._read_structured({"xml": xml, "person": filer, "investor_name": filer["name"]},
                                       "Tactical", "0002041208", ["Tactical"])
        assert [(m["name"], m["name_basis"]) for m in st.group_members] == [("Justus Parmar", "record")]
        # the statement's own list of reporting persons is the filing's spelling
        assert "Parmar Justus" in st.names

    @pytest.mark.parametrize("typed, code, shown", [
        ("PARMAR JUSTUS", "IN", "Justus Parmar"),        # turned by the record, then a name's casing (item 188)
        ("JUSTUS PARMAR", "IN", "Justus Parmar"),
        ("PARMAR HOLDINGS", "CO", "PARMAR HOLDINGS"),     # a company stays as its filer typed it
    ])
    def test_a_person_typed_in_capitals_gets_a_names_casing(self, monkeypatch, typed, code, shown):
        from app.scraper import sec_13dg, sec_13dg_xml, sec_filer, sec_names
        xml = sec_13dg_xml._parse_13dg_xml(_fixture("13d_tactical.xml"))
        filer, member = xml["persons"]
        member.update({"cik": "0001999999", "name": typed, "type_code": code})
        monkeypatch.setattr(sec_names, "lists_exactly", lambda n: True)
        monkeypatch.setattr(sec_filer, "fetch_filer_name", lambda c: "PARMAR JUSTUS")
        st = sec_13dg._read_structured({"xml": xml, "person": filer, "investor_name": filer["name"]},
                                       "Tactical", "0002041208", ["Tactical"])
        assert [m["name"] for m in st.group_members] == [shown]


class TestACountThatHoldsSharesStillToBeIssued:
    """Findings item 248: the explanation of a 13D/G speaks of warrants, notes
    or a blocker in many wordings; such a statement is never divided again and
    its total is nobody else's. The real sentences."""

    RENESAS = ("Item 9 is based on (i) 16,852,372 shares of Common Stock and (ii) 1,893,483 shares of Common "
               "Stock currently issuable upon conversion of the Issuer's 2.5% Convertible Second Lien Senior "
               "Secured Notes due 2031 (the \"Convertible Notes\") held by Renesas Electronics America Inc.")
    SLATE_PATH = ("Includes 2,000,000 shares of Common Stock (as defined in Item 2(a)) issuable upon exercise of "
                  "warrants. As more fully described in Item 4, certain of these warrants are subject to a 9.99% "
                  "beneficial ownership blocker and the percentage set forth on row (11) and the number of shares "
                  "of Common Stock set forth on rows (6), (8) and (9) give effect to such blocker.")
    WALMART = ("The percentage used herein and in the rest of this Schedule 13D is calculated based upon "
               "129,873,381 shares of the Issuer's Class A Common Stock outstanding as of August 3, 2026, as "
               "disclosed in the Issuer's Quarterly Report on Form 10-Q, and after giving effect to the exchange "
               "of all 61,350,823 OpCo Units held by the Reporting Person into an equal number of shares.")
    JANE_STREET = ("The reported holding includes 1,555,555.57 shares that can be acquired from warrants held by "
                   "Jane Street Global Trading, LLC. The % ownership calculation uses 90,009,241 outstanding "
                   "shares which is based on (1) 88,453,685 shares outstanding as of September 25, 2026.")
    VIVO = ("The percentage is based on 62,754,200 shares of Common Stock of the Issuer outstanding as of "
            "November 4, 2026. The pre-funded warrants contain provisions preventing such warrants from being "
            "exercised into shares of Common Stock, if such exercise would result in the holder or its affiliates "
            "obtaining greater than 9.99% of the Issuer's voting securities. However, the amounts reported in rows "
            "5, 7 and 9 herein represent the number of shares of Common Stock that would be issuable upon full "
            "exercise of the pre-funded warrants, without giving effect to the blocking provisions.")
    # … and three that speak of none
    SCULPTOR = ("Sculptor Capital LP (\"Sculptor\"), a Delaware limited partnership, is the principal investment "
                "manager to a number of private funds and discretionary accounts. The Ordinary Shares reported in "
                "this Schedule 13G are held in the Account(s) managed by Sculptor and Sculptor-II.")
    SUSQUEHANNA = ("G1 Execution Services, LLC, SIG Brokerage, LP and Susquehanna Securities, LLC are affiliated "
                   "independent broker-dealers, which may be deemed a group. Each of the reporting persons "
                   "disclaims beneficial ownership of shares owned directly by another reporting person.")
    THE_ACT = ("Filed pursuant to Rule 13d-1(b) under the Securities Exchange Act of 1934. The shares are listed "
               "on the New York Stock Exchange. Based on 53,212,855 shares outstanding as reported in the "
               "Issuer's Form 10-Q.")

    @pytest.mark.parametrize("text", [RENESAS, SLATE_PATH, WALMART, JANE_STREET, VIVO])
    def test_its_words_say_so(self, text):
        from app.scraper.sec_13dg_text import counts_unissued_shares
        assert counts_unissued_shares(text) is True

    @pytest.mark.parametrize("text", [SCULPTOR, SUSQUEHANNA, THE_ACT, "", None])
    def test_a_plain_statement_does_not(self, text):
        from app.scraper.sec_13dg_text import counts_unissued_shares
        assert counts_unissued_shares(text) is False

    @pytest.mark.parametrize("words", [
        "issuable", "a warrant", "Convertible Notes", "exchangeable units", "options exercisable within 60 days",
        "pre-funded", "prefunded", "a beneficial ownership blocker", "the blocking provisions",
        "a 4.99% beneficial ownership limitation", "upon conversion", "upon the exercise", "assuming full exchange",
        "after such redemption", "in exchange for its units", "may be acquired", "the right to acquire",
        "stock options to purchase 10,000 shares",
        "options to buy 5,001,631 Shares",               # Susquehanna on Strive (findings item 256)
    ])
    def test_each_wording_alone_is_enough(self, words):
        from app.scraper.sec_13dg_text import counts_unissued_shares
        assert counts_unissued_shares(f"The Reporting Person holds shares and {words}.") is True

    def test_a_total_the_statement_writes_is_told_from_one_worked_back(self):
        from app.scraper.sec_13dg_text import states_total_of
        # the percent IS the count of a total the statement writes
        assert states_total_of(self.THE_ACT, 2926707, 5.5) is True
        # Vivo writes a total, but 7,906,436 of it is 12.6 %, not the 9.99 % filed
        assert states_total_of(self.VIVO, 7906436, 9.99) is False
        # Jane Street's 88,453,685 is the class without its own warrants: 7.62 %, filed 7.5
        assert states_total_of(self.JANE_STREET, 6736226, 7.5) is False
        assert states_total_of("", 2926707, 5.5) is False                    # nothing written
        assert states_total_of(self.THE_ACT, None, 5.5) is False
        assert states_total_of(self.THE_ACT, 2926707, None) is False


def _st(name, filed, pct, shares, total, as_of=None, cls="Common Stock", **more):
    return {"investor_name": name, "investor_cik": name, "form_type": "SCHEDULE 13G", "file_date": filed,
            "event_date": as_of, "stake_percent": pct, "shares": shares, "shares_outstanding": total,
            "share_class": cls, "until": None, **more}


class TestATotalWorkedBackFromCountAndPercent:
    """Findings item 248: where a statement writes no total, the reader works
    one back from "N shares are P %". It agrees with itself whatever the two
    numbers mean, so it is the class's total only when a second holder's
    agrees, and a count is not divided again where a statement of the same
    days says its total is another measure. The statements as filed."""

    def wolfspeed(self):
        return [
            _st("Citadel Securities GP LLC", "2026-11-16", 5.5, 2926707, 53212855, "2026-09-30"),
            _st("Morgan Stanley", "2026-11-13", 5.1, 2675399, 52458804, "2026-09-30"),
            _st("Capital Research Global Investors", "2026-07-06", 3.4, 1831822, 53877118, "2026-06-30"),
            _st("Sculptor Capital LP", "2026-05-20", 6.16, 3172783, 51506218, "2026-05-13"),
            _st("Slate Path Capital LP", "2026-05-15", 9.99, 6438156, 64446006, "2026-03-31", unissued_shares=True),
            _st("Renesas Electronics America Inc.", "2026-05-11", 39.9, 18745855, 46982093, "2026-03-31",
                unissued_shares=True),
            _st("Allianz Global Investors GmbH", "2026-05-06", 3.1, 1400509, 45177710, "2026-03-31"),
            _st("Voya Financial, Inc.", "2026-05-05", 3.1, 1400509, 45177710, "2026-03-31"),
        ]

    def test_a_count_with_unissued_shares_stays_as_filed(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.wolfspeed()
        _restate_against_newest_denominator(fs)
        by = {f["investor_name"]: f for f in fs}
        slate, renesas = by["Slate Path Capital LP"], by["Renesas Electronics America Inc."]
        assert (slate["stake_percent"], slate["shares_outstanding"], slate["denominator_date"]) == (9.99, 64446006, None)
        assert (renesas["stake_percent"], renesas["denominator_date"]) == (39.9, None)       # not 35.2 %
        # the others are divided by November's total, which Morgan Stanley's numbers bear out
        assert by["Sculptor Capital LP"]["stake_percent"] == pytest.approx(5.9624, abs=0.001)
        assert by["Sculptor Capital LP"]["denominator_date"] == "2026-11-16"
        assert by["Allianz Global Investors GmbH"]["stake_percent"] == pytest.approx(2.6319, abs=0.001)

    def test_its_total_is_nobody_elses(self):
        # the older statements alone, as the table pass read them: Slate Path's 64.4 M was
        # the newest "total" and Renesas read 29.1 %, Allianz 2.2 %
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = [f for f in self.wolfspeed() if f["file_date"] < "2026-05-20"]
        _restate_against_newest_denominator(fs)
        assert all(f["denominator_date"] is None for f in fs)
        assert [f["stake_percent"] for f in fs] == [9.99, 39.9, 3.1, 3.1]

    def test_its_total_is_nobody_elses_though_it_writes_one(self):
        # Capital Ventures' kind: the newest statement writes a total — the class plus its own
        # warrants. Written or not, it is this filer's alone.
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = [_st("Newest", "2026-11-16", 8.6, 4620035, 53721337, "2026-09-30", unissued_shares=True, total_stated=True),
              _st("Older", "2026-05-20", 6.16, 3172783, 51506218, "2026-05-13")]
        _restate_against_newest_denominator(fs)
        assert fs[1]["denominator_date"] is None and fs[1]["stake_percent"] == 6.16
        fs[0]["unissued_shares"] = False                                      # a plain one is
        _restate_against_newest_denominator(fs)
        assert fs[1]["denominator_date"] == "2026-11-16"

    def test_a_count_of_a_total_its_statement_writes_is_not_contradicted(self):
        # the statement says what its percent is of; a neighbour whose numbers disagree is the odd one
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        cls = "Class A Common Stock"
        fs = [_st("Antonio J. Gracias", "2026-11-16", 5.5, 457614684, 8320266982, "2026-09-30", cls, total_stated=True),
              _st("Google LLC", "2026-08-14", 7.2, 551189500, 7655409722, "2026-06-30", cls),
              _st("Other", "2026-08-13", 10.0, 1100000000, 11000000000, "2026-06-30", cls, total_stated=True)]
        _restate_against_newest_denominator(fs)
        assert fs[2]["denominator_date"] == "2026-11-16"                      # written total: restated
        fs[2] = _st("Other", "2026-08-13", 10.0, 1100000000, 11000000000, "2026-06-30", cls)
        fs[1] = _st("Google LLC", "2026-08-14", 7.2, 551189500, 7655409722, "2026-06-30", cls)
        _restate_against_newest_denominator(fs)
        assert fs[2]["denominator_date"] is None                              # worked back: Google's says otherwise

    def test_a_total_no_second_holder_bears_out_is_not_the_classs(self):
        # Strive, 16 November 2026: three statements of one day imply 75.6 M, 89.2 M and
        # 78.8 M shares; FMR's of ten days before, 117.5 M. None is anybody else's total.
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        cls = "Class A Common Stock, $0.001 par value"
        fs = [
            _st("Alyeska Investment Group, L.P.", "2026-11-16", 8.54, 6460099, 75645187, "2026-09-30", cls),
            _st("Susquehanna Securities, LLC", "2026-11-16", 6.6, 5884324, 89156424, "2026-09-30", cls),
            _st("Anson Funds Management LP", "2026-11-16", 4.7, 3703703, 78802191, "2026-09-30", cls),
            _st("Jane Street Group, LLC", "2026-11-12", 7.5, 6736226, 89816347, "2026-09-30", cls, unissued_shares=True),
            _st("Fmr LLC", "2026-11-06", 8.1, 9514519, 117463198, "2026-10-30", cls),
            _st("BlackRock, Inc.", "2026-04-27", 6.1, 3628716, 59487148, "2026-03-31", "Class A Stock"),
        ]
        _restate_against_newest_denominator(fs)
        assert all(f["denominator_date"] is None for f in fs)
        assert fs[4]["stake_percent"] == 8.1                                  # FMR: not 12.58 %
        assert fs[3]["stake_percent"] == 7.5                                  # Jane Street: not 8.9 %

    def rh(self):
        # RH, as read on 2026-12-15 (findings item 282). The founder's 13D/A of 7 December says
        # nothing of his 1.7 M options, which are in his count and in his percentage.
        return [
            _st("Gary G. Friedman", "2026-12-07", 23.88, 4926337, 20629552, "2026-12-04"),
            _st("Alyeska Investment Group, L.P.", "2026-11-16", 4.16, 787030, 18918990, "2026-09-30"),
            _st("Susquehanna Securities, LLC", "2026-11-16", 4.0, 753196, 18829900, "2026-09-30"),
            _st("Citadel Securities GP LLC", "2026-08-14", 3.6, 673259, 18701639, "2026-06-30", total_stated=True),
            _st("BlackRock, Inc.", "2026-07-29", 9.9, 1863407, 18822293, "2026-06-30"),
        ]

    def test_a_holder_whose_numbers_allow_any_total_bears_nobody_out(self):
        # Susquehanna's "4.0 %" is 16.7–21.5 M shares: it "agreed" with the founder's 20.6 M,
        # the three exact holders (18.7–18.9 M) did not, and BlackRock read 9.03 %
        from app.scraper.sec_13dg import _is_class_total, _restate_against_newest_denominator, _tells
        fs = self.rh()
        assert not _tells(fs[2]) and all(_tells(f) for f in fs if f is not fs[2])
        assert not _is_class_total(fs[0], fs)
        _restate_against_newest_denominator(fs)
        by = {f["investor_name"]: f for f in fs}
        # the newest total that IS the class's is Alyeska's, which BlackRock's numbers bear out
        assert by["BlackRock, Inc."]["stake_percent"] == pytest.approx(9.8494, abs=0.0001)      # was 9.0327
        assert by["BlackRock, Inc."]["denominator_date"] == "2026-11-16"
        assert by["Gary G. Friedman"]["stake_percent"] == 23.88

    def test_then_the_issuers_own_count_is_the_classs_total(self):
        from types import SimpleNamespace
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.rh()
        count = SimpleNamespace(total=18933791.0, as_of="2026-12-04", by_class={}, underlying=False, foreign=False,
                                ads_ratios=())
        _restate_against_newest_denominator(fs, count_at=lambda day: count)
        by = {f["investor_name"]: f for f in fs}
        assert by["BlackRock, Inc."]["stake_percent"] == pytest.approx(9.8417, abs=0.0001)      # was 9.0327
        assert by["BlackRock, Inc."]["denominator_date"] == "2026-12-04"
        assert by["Gary G. Friedman"]["stake_percent"] == 23.88

    def test_a_second_exact_holder_still_bears_it_out(self):
        from app.scraper.sec_13dg import _is_class_total
        fs = self.rh()
        fs.append(_st("Second", "2026-12-01", 5.12, 1056000, 20625000, "2026-11-30"))
        assert _is_class_total(fs[0], fs)

    def test_numbers_that_allow_any_total_are_not_the_classs_total_either(self):
        # Andersen: JPMorgan's "0.9 %" of 184,545 shares is 19.4–21.7 M; Brown Advisory's 4.7 %
        # lies inside it, and the midpoint 20,505,000 would have been everybody's total
        from app.scraper.sec_13dg import _is_class_total, _tells
        cls = "Class A common stock"
        fs = [_st("Jpmorgan Chase & Co.", "2026-12-04", 0.9, 184545, 20505000, "2026-11-30", cls),
              _st("Brown Advisory Inc", "2026-12-07", 4.7, 927920, 19742979, "2026-11-30", cls)]
        assert not _tells(fs[0]) and _tells(fs[1])
        assert not _is_class_total(fs[0], fs) and not _is_class_total(fs[1], fs)
        fs[0]["total_stated"] = True                                  # a total the statement writes is a number
        assert _is_class_total(fs[0], fs)

    @pytest.mark.parametrize("pct, shares, tells", [
        (1.4, 112706798, True),        # The Founders Fund on SpaceX: 7.8–8.3 bn, 7 % wide
        (1.1, 1000000, True),          # one decimal from 1.1 % up
        (0.9, 184545, False),
        (4.0, 753196, False),          # reads as a whole number: half a point either way
        (11.0, 1000000, True),         # a whole one from 11 % up
        (10.0, 1000000, False),
        (0.25, 1000000, True),         # two decimals
        (0.4, 1000000, False),
    ])
    def test_which_numbers_tell_a_total(self, pct, shares, tells):
        from app.scraper.sec_13dg import _tells
        assert _tells(_st("H", "2026-11-16", pct, shares, round(shares / pct * 100), "2026-09-30")) is tells

    def test_a_statement_without_a_total_tells_none(self):
        from app.scraper.sec_13dg import _tells
        assert _tells(_st("H", "2026-11-16", 5.5, 100, 0, "2026-09-30", total_stated=True)) is False
        assert _tells(_st("H", "2026-11-16", 0.04, 100, 250000, "2026-09-30")) is False     # 0.04 ± 0.005: 25 % wide

    def test_the_same_shares_reported_twice_are_one_witness(self):
        # Voya and its adviser Allianz report the same 1,400,509 shares: alone they bear nothing out
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = [f for f in self.wolfspeed() if f["investor_name"].startswith(("Allianz", "Voya"))]
        fs.append(_st("Point72 Asset Management, L.P.", "2026-02-17", 3.8, 1300000, 34210526, "2025-12-31"))
        _restate_against_newest_denominator(fs)
        assert all(f["denominator_date"] is None for f in fs)
        # a second holder with shares of its own does
        fs = [f for f in self.wolfspeed() if f["investor_name"].startswith(("Allianz", "Voya"))]
        fs += [_st("Fmr LLC", "2026-05-04", 2.2, 1000118, 45459909, "2026-03-31"),
               _st("Point72 Asset Management, L.P.", "2026-02-17", 3.8, 1300000, 34210526, "2025-12-31")]
        _restate_against_newest_denominator(fs)
        assert fs[-1]["denominator_date"] == "2026-05-06" and fs[-1]["shares_outstanding"] == 45177710

    def test_a_total_the_statement_writes_needs_no_second_holder(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = [_st("Newer", "2026-11-16", 5.5, 2926707, 53212855, "2026-09-30", total_stated=True),
              _st("Older", "2026-05-20", 6.16, 3172783, 51506218, "2026-05-13")]
        _restate_against_newest_denominator(fs)
        assert fs[1]["denominator_date"] == "2026-11-16"
        fs[0]["total_stated"] = False
        fs[1] = _st("Older", "2026-05-20", 6.16, 3172783, 51506218, "2026-05-13")
        _restate_against_newest_denominator(fs)
        assert fs[1]["denominator_date"] is None and fs[1]["stake_percent"] == 6.16

    def test_an_agreeing_total_may_be_a_year_old_but_not_older(self):
        # CNB Financial: Wellington's 29.4 M of November 2026 and BlackRock's 29.5 M of October 2025
        from app.scraper.sec_13dg import _restate_against_newest_denominator

        def cnb(blackrock_filed, blackrock_as_of):
            return [_st("Wellington Management Group LLP", "2026-11-16", 7.7, 2266564, 29435896, "2026-09-30"),
                    _st("BlackRock, Inc.", blackrock_filed, 6.4, 1890651, 29541422, blackrock_as_of),
                    _st("Dimensional Fund Advisors LP", "2025-04-15", 5.1, 1073867, 21056216, "2025-03-31")]
        fs = cnb("2025-10-17", "2025-09-30")
        _restate_against_newest_denominator(fs)
        assert fs[2]["stake_percent"] == pytest.approx(3.6482, abs=0.001) and fs[2]["denominator_date"] == "2026-11-16"
        fs = cnb("2025-07-20", "2025-06-30")                                   # 15 months before: no witness any more
        _restate_against_newest_denominator(fs)
        assert fs[2]["denominator_date"] is None

    def test_a_count_whose_total_is_another_measure_is_not_divided_again(self):
        # SpaceX: Musk's 13G has no word of explanation; its numbers imply 13.3 bn shares,
        # Google's of the next day 7.7 bn
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        cls = "Class A Common Stock"
        fs = [_st("Antonio J. Gracias", "2026-11-16", 5.5, 457614684, 8320266982, "2026-09-30", cls),
              _st("The Founders Fund II, LP", "2026-11-13", 1.4, 112706798, 8050485571, "2026-09-30", cls),
              _st("Google LLC", "2026-08-14", 7.2, 551189500, 7655409722, "2026-06-30", cls),
              _st("Elon R. Musk", "2026-08-13", 48.4, 6418547515, 13261461808, "2026-06-30", cls)]
        _restate_against_newest_denominator(fs)
        musk, google = fs[3], fs[2]
        assert (musk["stake_percent"], musk["denominator_date"]) == (48.4, None)            # not 77.1 %
        # of the two that disagree, the one nearer the class's total is divided again
        assert google["stake_percent"] == pytest.approx(6.6247, abs=0.001) and google["denominator_date"] == "2026-11-16"

    def test_statements_of_other_days_do_not_contradict(self):
        # Wolfspeed's class grew from 45 M (31 March) to 51.5 M (13 May): FMR's statement as of
        # March and Sculptor's as of May are filed a fortnight apart and both are right
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.wolfspeed()
        _restate_against_newest_denominator(fs)
        assert {f["investor_name"]: f["denominator_date"] for f in fs}["Voya Financial, Inc."] == "2026-11-16"
        # … as of the same days they would: the one farther from the class's total stays
        fs = self.wolfspeed()
        for f in fs:
            if f["investor_name"].startswith(("Allianz", "Voya")):
                f["event_date"] = "2026-05-10"
        _restate_against_newest_denominator(fs)
        by = {f["investor_name"]: f for f in fs}
        assert by["Voya Financial, Inc."]["denominator_date"] is None
        assert by["Sculptor Capital LP"]["denominator_date"] == "2026-11-16"

    def test_every_decision_is_taken_on_the_numbers_as_filed(self):
        # whatever the order of the list: a statement restated first must not change
        # what the next one is held against
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        a, b = self.wolfspeed(), list(reversed(self.wolfspeed()))
        for statements in (a, b):
            _restate_against_newest_denominator(statements)
        assert sorted((f["investor_name"], f["stake_percent"], f["denominator_date"]) for f in a) == \
               sorted((f["investor_name"], f["stake_percent"], f["denominator_date"]) for f in b)

    @pytest.mark.parametrize("pct,count,lo,hi", [
        (5.1, 2675399, 51949495, 52978198),      # one decimal: ± 0.05
        (9.99, 6438156, 64413767, 64478277),     # two decimals: ± 0.005
        (5.0, 1000000, 18181818, 22222222),      # "5": ± 0.5
    ])
    def test_a_worked_back_total_is_as_exact_as_its_percent(self, pct, count, lo, hi):
        from app.scraper.sec_13dg import _total_range
        got = _total_range({"stake_percent": pct, "shares": count, "shares_outstanding": round(count / pct * 100)})
        assert got == pytest.approx((lo, hi), rel=1e-6)
        stated = _total_range({"stake_percent": pct, "shares": count, "shares_outstanding": 123, "total_stated": True})
        assert stated == (123, 123)


def test_a_structured_statement_says_what_its_explanation_speaks_of():
    """The reader sets both marks of findings item 248 from the comment of the XML."""
    from app.scraper import sec_13dg
    xml = {"issuer_cik": "0000895419", "issuer_name": "Wolfspeed, Inc.", "class_title": "Common Stock",
           "schedule": "13G", "event_date": "2026-03-31", "persons": [], "signatures": [], "raw_text": "",
           "comment_text": TestACountThatHoldsSharesStillToBeIssued.RENESAS, "final_report": None, "issuer_cusip": None}
    person = {"name": "Renesas Electronics America Inc.", "cik": None, "sole_voting": 0, "shared_voting": 4463772,
              "sole_dispositive": 0, "shared_dispositive": 18745855, "aggregate": 18745855, "percent": 39.9,
              "type_code": "CO"}
    xml["persons"] = [person]
    inv = {"investor_name": "Renesas Electronics America Inc.", "investor_cik": "0000703361", "xml": xml,
           "person": person, "form_type": "SCHEDULE 13G/A", "file_date": "2026-05-11"}
    st = sec_13dg._read_structured(inv, "Wolfspeed, Inc.", "0000895419", ["Wolfspeed, Inc."])
    assert st.unissued is True and st.total_stated is False
    held = sec_13dg._holding(inv, st, None, None, None)
    assert held["unissued_shares"] is True and held["total_stated"] is False
    # a plain statement that writes its total
    xml["comment_text"] = "Based on 46,982,093 shares outstanding as reported in the Issuer's Form 10-Q."
    st = sec_13dg._read_structured(inv, "Wolfspeed, Inc.", "0000895419", ["Wolfspeed, Inc."])
    assert st.unissued is False and st.total_stated is True


class TestTheGuardReadsTheWholeExplanation:
    """Findings item 256: a 13G that names its warrants in Item 4 or in the
    exhibit note, with an empty cover comment, holds unissued shares all the
    same."""

    def _read(self, **texts):
        from app.scraper import sec_13dg
        person = {"name": "Alyeska Investment Group, L.P.", "cik": None, "sole_voting": 0, "shared_voting": 6460099,
                  "sole_dispositive": 0, "shared_dispositive": 6460099, "aggregate": 6460099, "percent": 8.54,
                  "type_code": "IA"}
        xml = {"issuer_cik": "0001920406", "issuer_name": "Strive, Inc.", "issuer_cusip": None,
               "class_title": "Class A Common Stock", "event_date": "2026-09-30", "persons": [person],
               "signatures": [], "schedule": "13G", "raw_text": "", "final_report": None, **texts}
        inv = {"investor_name": person["name"], "investor_cik": "0001453072", "xml": xml, "person": person,
               "form_type": "SCHEDULE 13G/A", "file_date": "2026-11-16"}
        return sec_13dg._read_structured(inv, "Strive, Inc.", "0001920406", ["Strive, Inc."])

    WARRANTS = "6,460,099 shares, consisting of (i) 6,417,592 shares issuable upon exercise of warrants and (ii) 42,507"

    def test_words_outside_the_cover_comment_count(self):
        st = self._read(comment_text="", explained_text=self.WARRANTS)
        assert st.unissued is True

    def test_a_percent_explained_outside_the_comment_is_the_filers_own(self):
        # count / (class + its own shares), said in Item 4: item 169's reading
        st = self._read(comment_text="", explained_text=(
            "dividing 6,460,099 by 75,645,000 shares outstanding as increased by the shares held"))
        assert st.own_conversion is True

    def test_a_plain_explanation_is_a_plain_count(self):
        st = self._read(comment_text="", explained_text="Rows 5 through 9 are incorporated by reference. 6460099 0")
        assert st.unissued is False and st.own_conversion is False

    def test_a_reading_without_the_explanation_falls_back_to_the_comment(self):
        st = self._read(comment_text=self.WARRANTS)
        assert st.unissued is True


class TestTheExplanationAsReadAndChecked:
    """Findings item 253: where a model read the explanation and the check let
    its answer stand, the reader knows what the count is made of."""
    HELD = "Item 9 is based on (i) 16,852,372 shares of Common Stock held by REA"
    NOTES = "(ii) 1,893,483 shares of Common Stock currently issuable upon conversion of the Notes held by REA"
    TEXT = f"{HELD} and {NOTES}."
    ACC = "0000703361-26-000012"

    def _read(self, monkeypatch, answer=None, text=None, aggregate=18_745_855):
        from app.scraper import sec_13dg
        from app.scraper import statement_explanations as se
        text = text or self.TEXT
        store = {}
        monkeypatch.setattr(se.objectstore, "enabled", lambda: True)
        monkeypatch.setattr(se.objectstore, "get", lambda key: store.get(key))
        monkeypatch.setattr(se.objectstore, "put", lambda key, data, content_type="": store.__setitem__(key, data) or True)
        monkeypatch.setattr(se, "_kept", {})
        person = {"name": "Renesas Electronics America Inc.", "cik": None, "sole_voting": aggregate, "shared_voting": 0,
                  "sole_dispositive": aggregate, "shared_dispositive": 0, "aggregate": aggregate, "percent": 39.9,
                  "type_code": "CO"}
        xml = {"issuer_cik": "0000895419", "issuer_name": "Wolfspeed, Inc.", "issuer_cusip": None,
               "class_title": "Common Stock", "event_date": "2026-05-01", "persons": [person], "signatures": [],
               "schedule": "13G", "raw_text": "", "final_report": None, "comment_text": "", "explained_text": text}
        if answer:
            case = se.case_of(xml, person, self.ACC)
            store[se.key_for(self.ACC)] = json.dumps({"v": se.RECORD_VERSION, **case, "answers": [
                {"model": "claude-fable-5-2", "prompt_version": se.PROMPT_VERSION, "answer": answer}]}).encode()
        inv = {"investor_name": person["name"], "investor_cik": "0000703361", "xml": xml, "person": person,
               "form_type": "SCHEDULE 13G/A", "file_date": "2026-05-11", "accession": self.ACC}
        return sec_13dg._read_structured(inv, "Wolfspeed, Inc.", "0000895419", ["Wolfspeed, Inc."]), store

    def _answer(self, **over):
        return {"counts_unissued": "yes", "held": 16_852_372, "unissued": 1_893_483, "capped": False, "other_class": False,
                "stated_total": None, "quote_held": self.HELD, "quote_unissued": self.NOTES, "quote_total": None,
                "quote_reason": None, **over}

    def _filer_side(self, monkeypatch, answer=None):
        """The same statement read by the HOLDER's scrape (`sec_holdings`)."""
        from app.scraper import sec_holdings, sec_13dg_xml
        st, _ = self._read(monkeypatch, answer)          # fills the store, and is the issuer side's reading
        xml = {"issuer_cik": "0000895419", "issuer_name": "Wolfspeed, Inc.", "issuer_cusip": None,
               "class_title": "Common Stock", "event_date": "2026-05-01", "signatures": [], "schedule": "13G",
               "raw_text": "", "final_report": None, "comment_text": "", "explained_text": self.TEXT,
               "persons": [{"name": "Renesas Electronics America Inc.", "cik": None, "sole_voting": 18_745_855,
                            "shared_voting": 0, "sole_dispositive": 18_745_855, "shared_dispositive": 0,
                            "aggregate": 18_745_855, "percent": 39.9, "type_code": "CO"}]}
        monkeypatch.setattr(sec_13dg_xml, "_fetch_13dg_xml", lambda cik, accession: xml)
        return st, sec_holdings._parse_holding_filing("0000703361", self.ACC)

    def test_the_holders_own_scrape_reads_the_same_as_the_issuers(self, monkeypatch):
        # findings item 261: General Atlantic's holding of Korsana was written by its own scrape, without them
        from app.scraper import sec_13dg
        st, row = self._filer_side(monkeypatch, self._answer())
        assert {k: row[k] for k in sec_13dg.makeup_fields(st)} == sec_13dg.makeup_fields(st)
        assert (row["held_shares"], row["unissued_count"], row["unissued_shares"]) == (16_852_372, 1_893_483, True)
        assert row["held_percent"] == pytest.approx(37.38, abs=0.02)

    def test_the_holders_own_scrape_holds_an_unasked_statement_back_too(self, monkeypatch):
        _, row = self._filer_side(monkeypatch)
        assert (row["held_shares"], row["held_percent"], row["unissued_shares"]) == (None, None, True)

    def test_a_filer_side_holding_carries_what_its_count_is_made_of(self):
        from unittest.mock import patch
        from app.scraper import sec_holdings
        parsed = {"subject_cik": "0000000222", "subject_name": "Example", "percent": 39.9, "stake": 39.9, "voting": None,
                  "accession": "a-1", "event_date": "2026-05-01", "read_from": "field", "shares": 18_745_855,
                  "own_conversion": False, "unissued_shares": True, "counts_unissued": True, "unissued_count": 1_893_483,
                  "held_shares": 16_852_372, "held_percent": 37.3761}
        with patch.object(sec_holdings, "_iter_filing_pages",
                          return_value=iter([[{"form": "SCHEDULE 13G", "accession": "a-1", "date": "2026-05-11"}]])), \
             patch.object(sec_holdings, "_parse_holding_filing", return_value=parsed):
            [row] = sec_holdings.fetch_filer_holdings("0000000777")
        assert {k: row[k] for k in sec_holdings.MAKEUP_KEYS} == {k: parsed[k] for k in sec_holdings.MAKEUP_KEYS}
        from app.scraper import sec_13dg
        assert set(sec_holdings.MAKEUP_KEYS) == set(sec_13dg.makeup_fields(sec_13dg._Statement()))

    @pytest.mark.parametrize("own, unissued, may", [(False, False, False), (True, False, True), (False, True, True)])
    def test_whether_the_count_may_hold_shares_still_to_be_issued(self, own, unissued, may):
        # findings item 252: a percentage that assumes the holder's own conversion counts them as well
        from app.scraper import sec_13dg
        assert sec_13dg.makeup_fields(sec_13dg._Statement(own_conversion=own, unissued=unissued))["counts_unissued"] is may

    def test_unasked_the_statement_is_held_back_and_its_case_kept(self, monkeypatch):
        st, store = self._read(monkeypatch)
        assert (st.unissued, st.unissued_count) == (True, None)
        [record] = [json.loads(v) for v in store.values()]
        assert record["text"] == self.TEXT and record["aggregate"] == 18_745_855 and record["answers"] == []

    def test_a_checked_split_gives_the_unissued_count(self, monkeypatch):
        st, _ = self._read(monkeypatch, self._answer())
        assert (st.unissued, st.unissued_count) == (True, 1_893_483)
        assert st.held_count == 16_852_372                           # … and the shares that are held (option B)

    def test_a_split_of_the_cover_is_not_one_of_a_count_read_otherwise(self, monkeypatch):
        # a member of a bloc is written with the shares it can dispose of alone, not the bloc's aggregate
        from app.scraper import sec_13dg_xml
        monkeypatch.setattr(sec_13dg_xml, "_shares_held", lambda *a, **k: 16_852_372)
        st, _ = self._read(monkeypatch, self._answer())
        assert (st.shares, st.unissued, st.unissued_count, st.held_count) == (16_852_372, True, None, None)

    def test_an_answer_that_fails_the_check_changes_nothing(self, monkeypatch):
        st, _ = self._read(monkeypatch, self._answer(held=16_852_000))
        assert (st.unissued, st.unissued_count, st.held_count) == (True, None, None)

    def test_a_capped_percent_stays_as_filed(self, monkeypatch):
        cap = "The Notes are subject to a 39.9% beneficial ownership limitation."
        st, _ = self._read(monkeypatch, self._answer(capped=True, quote_reason=cap), text=f"{self.TEXT} {cap}")
        assert (st.unissued, st.unissued_count) == (True, None)
        # … and the shares it holds are known all the same: the cap limits the percent, not them (the real
        # Renesas: "gives effect to the 39.9% beneficial ownership limitation")
        assert st.held_count == 16_852_372

    def test_unasked_nothing_is_known_of_the_held_shares(self, monkeypatch):
        st, _ = self._read(monkeypatch)
        assert st.held_count is None

    BOILERPLATE = "presuming that all warrants, if any, held by the reporting person were exercised, of which it holds none"

    def test_words_that_were_not_about_the_count_lift_the_guard(self, monkeypatch):
        total = "based on 46,982,093 shares outstanding"
        no = self._answer(counts_unissued="no", held=None, unissued=None, quote_held=None, quote_unissued=None,
                          quote_reason=self.BOILERPLATE, stated_total=46_982_093, quote_total=total)
        st, _ = self._read(monkeypatch, no, text=f"{self.BOILERPLATE}; {total}")
        assert (st.unissued, st.unissued_count) == (False, None)

    def test_without_a_total_that_proves_it_they_do_not(self, monkeypatch):
        """Findings item 260: Millennium's clause stands on every statement of its own."""
        no = self._answer(counts_unissued="no", held=None, unissued=None, quote_held=None, quote_unissued=None,
                          quote_reason=self.BOILERPLATE, stated_total=None, quote_total=None)
        st, _ = self._read(monkeypatch, no, text=self.BOILERPLATE)
        assert (st.unissued, st.unissued_count, st.held_count) == (True, None, None)

    def test_a_percent_that_is_on_the_filers_own_basis_stays_held_back_whatever_is_said(self, monkeypatch):
        # item 169's arithmetic guard is not the words' to lift
        total = "which makes 46,982,093 shares"
        text = ("dividing 18,745,855 by 45,088,610 shares outstanding as increased by the shares issuable upon conversion "
                f"of the Notes held, if any, {total}")
        no = self._answer(counts_unissued="no", held=None, unissued=None, quote_held=None, quote_unissued=None, quote_reason=text,
                          stated_total=46_982_093, quote_total=total)
        st, store = self._read(monkeypatch, no, text=text)
        from app.scraper import statement_explanations as se
        assert se.check(no, json.loads(next(iter(store.values()))))["kind"] == "plain"      # the check lets it stand
        assert st.own_conversion is True and st.unissued is True

    def test_a_plain_statement_keeps_no_case(self, monkeypatch):
        st, store = self._read(monkeypatch, text="Rows 5 through 9 are incorporated by reference.")
        assert st.unissued is False and store == {}


class TestTheHeldShares:
    """Findings item 253, option B: the issued shares among a count, as a
    percent of the class — what a company's holders are added up with."""

    def test_of_the_class_the_statements_own_percent_is_of(self):
        from app.stake_figures import held_percent
        # 18,745,855 = 39.9 % of (45,088,610 + 1,893,483): the class is 45.09 M, the held shares 37.4 % of it
        assert held_percent(18_745_855, 39.9, 16_852_372) == pytest.approx(37.38, abs=0.02)
        assert held_percent(18_745_855, 39.9, 16_852_372, 53_581_878) == pytest.approx(31.4516, abs=0.0001)

    @pytest.mark.parametrize("count, pct, held", [
        (18_745_855, 39.9, None),            # no checked split
        (1_831_822, 3.4, 0),                 # Capital Research on Wolfspeed: all of it notes
        (3_036_553, 5.91, 2),                # two shares of 48 million are no percent (`pct_of`)
        (18_745_855, 39.9, 18_745_856),      # more held than counted
        (18_745_855, None, 16_852_372), (None, 39.9, 16_852_372),
    ])
    def test_no_percent_where_there_is_none_to_state(self, count, pct, held):
        from app.stake_figures import held_percent
        assert held_percent(count, pct, held) is None

    def _filings(self, **renesas):
        f = lambda name, day, pct, shares, total, **more: {                     # noqa: E731
            "investor_name": name, "file_date": day, "stake_percent": pct, "shares": shares, "shares_outstanding": total,
            "share_class": "Common Stock", "form_type": "SCHEDULE 13G", "total_stated": True, **more}
        return [f("Citadel Securities GP LLC", "2026-11-16", 5.5, 2_947_003, 53_581_878),
                f("Renesas Electronics America Inc.", "2026-05-11", 39.9, 18_745_855, 46_982_093,
                  **{"unissued_shares": True, "held_shares": 16_852_372, "held_percent": 37.3761, "total_stated": False,
                     **renesas})]

    def _restate(self, filings):
        from app.scraper import sec_13dg
        sec_13dg._restate_against_newest_denominator(filings)
        return filings[1]

    def test_behind_a_cap_the_percent_stays_and_the_held_shares_meet_the_newest_total(self):
        r = self._restate(self._filings())
        assert (r["stake_percent"], r["denominator_date"], r["shares_outstanding"]) == (39.9, None, 46_982_093)
        assert r["held_percent"] == pytest.approx(16_852_372 / 53_581_878 * 100, abs=0.0001)     # 31.45

    def test_a_split_is_restated_and_its_held_shares_too(self):
        r = self._restate(self._filings(unissued_count=1_893_483))
        assert r["stake_percent"] == pytest.approx(33.79, abs=0.01) and r["held_percent"] == pytest.approx(31.4516, abs=0.0001)

    def test_the_newest_statement_keeps_its_own(self):
        filings = self._filings()
        filings[0].update(file_date="2026-03-01")
        assert self._restate(filings)["held_percent"] == 37.3761

    def test_not_across_a_split_of_the_stock(self):
        # a statement of before a 3-for-1 split: a third of the shares, of a third of the class —
        # over today's total its held shares would read 10.5 %
        filings = self._filings(held_shares=5_617_457)
        filings[1].update(shares=6_248_618, shares_outstanding=15_660_698)
        assert self._restate(filings)["held_percent"] == 37.3761

    def test_a_statement_without_a_split_gets_nothing(self):
        filings = self._filings(held_shares=None, held_percent=None)
        assert self._restate(filings)["held_percent"] is None


class TestRestatedOnItsOwnBasis:
    """Findings item 253: a count with a KNOWN number of shares still to be
    issued is divided by the class's newest total plus those shares."""

    def _filings(self, **renesas):
        f = lambda name, day, pct, shares, total, **more: {                     # noqa: E731
            "investor_name": name, "file_date": day, "stake_percent": pct, "shares": shares, "shares_outstanding": total,
            "share_class": "Common Stock", "form_type": "SCHEDULE 13G", "total_stated": True, **more}
        return [f("Citadel Securities GP LLC", "2026-11-16", 5.5, 2_947_003, 53_581_878),
                f("Renesas Electronics America Inc.", "2026-05-11", 39.9, 18_745_855, 46_982_093,
                  **{"unissued_shares": True, "unissued_count": 1_893_483, "total_stated": False, **renesas})]

    def _restate(self, filings):
        from app.scraper import sec_13dg
        sec_13dg._restate_against_newest_denominator(filings)
        return filings[1]

    def test_the_count_over_the_newest_total_plus_its_own_unissued_shares(self):
        r = self._restate(self._filings())
        assert r["stake_percent"] == pytest.approx(18_745_855 / (53_581_878 + 1_893_483) * 100, abs=0.001)   # 33.79
        assert (r["filed_stake_percent"], r["shares_outstanding"], r["denominator_date"]) == (39.9, 55_475_361, "2026-11-16")
        assert r["shares"] == 18_745_855

    def test_without_a_known_split_it_stays_as_filed(self):
        r = self._restate(self._filings(unissued_count=None))
        assert (r["stake_percent"], r["denominator_date"], r["shares_outstanding"]) == (39.9, None, 46_982_093)

    def test_it_still_gives_no_total_to_the_others(self):
        filings = self._filings()
        filings[0].update(file_date="2026-03-01")                    # Renesas's is now the newest statement
        self._restate(filings)
        assert (filings[0]["stake_percent"], filings[0]["denominator_date"]) == (5.5, None)
        assert filings[1]["stake_percent"] == 39.9                   # and nothing newer to divide it by

    def test_not_across_a_split(self):
        filings = self._filings(unissued_count=18_934_830)
        filings[1].update(shares=187_458_550, shares_outstanding=469_820_930)    # a statement of before a 1-for-10 reverse split
        r = self._restate(filings)
        assert (r["stake_percent"], r["denominator_date"]) == (39.9, None)

    def test_a_count_that_cannot_hold_that_many_unissued_shares_stays(self):
        r = self._restate(self._filings(unissued_count=20_000_000))
        assert (r["stake_percent"], r["denominator_date"]) == (39.9, None)


class TestStatementsReadInTwoCalls:
    """Findings item 248: the table pass reads an issuer's statements in two
    calls. The second restates its holders beside the first call's, as read."""

    def _read(self, statements, **kwargs):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_filer
        entries = [{"index_url": f"https://www.sec.gov/{f['investor_name']}-index.htm", "form_type": "SCHEDULE 13G",
                    "file_date": f["file_date"], "accession": f["investor_name"]} for f in statements]
        by = {f["investor_name"]: f for f in statements}

        def filer(raw, company_cik):
            f = by[raw["accession"]]
            return {"investor_name": f["investor_name"], "investor_cik": f["investor_name"], "index_url": raw["index_url"],
                    "primary_url": None, "xml": {"x": 1}, "person": {}}

        def read(inv, *_):
            f = by[inv["investor_name"]]
            return sec_13dg._Statement(pct=f["stake_percent"], reported=f["stake_percent"], shares=f["shares"],
                                       shares_total=f["shares_outstanding"], share_class=f["share_class"],
                                       event_date=f["event_date"], total_stated=bool(f.get("total_stated")),
                                       unissued=bool(f.get("unissued_shares")), names=[f["investor_name"]], passive=True)
        with patch.object(sec_13dg, "_filer_of", side_effect=filer), \
             patch.object(sec_13dg, "_read_structured", side_effect=read), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            return sec_13dg.fetch_ownership_filings("Wolfspeed, Inc.", "0000895419", limit=40, entries=entries, **kwargs)

    NEWER = [_st("Citadel Securities GP LLC", "2026-11-16", 5.5, 2926707, 53212855, "2026-09-30"),
             _st("Morgan Stanley", "2026-11-13", 5.1, 2675399, 52458804, "2026-09-30"),
             _st("T. Rowe Price Associates, Inc.", "2026-08-14", 11.1, 6098031, 54937216, "2026-06-30")]
    OLDER = [_st("Sculptor Capital LP", "2026-05-20", 6.16, 3172783, 51506218, "2026-05-13"),
             _st("Slate Path Capital LP", "2026-05-15", 9.99, 6438156, 64446006, "2026-03-31", unissued_shares=True)]

    def test_the_first_call_hands_on_what_it_read_as_filed(self):
        as_filed = []
        res = self._read(self.NEWER, as_filed=as_filed)
        trowe = next(f for f in res if f["investor_name"].startswith("T. Rowe"))
        assert trowe["denominator_date"] == "2026-11-16" and trowe["stake_percent"] == pytest.approx(11.4597, abs=0.001)
        kept = next(f for f in as_filed if f["investor_name"].startswith("T. Rowe"))
        assert (kept["stake_percent"], kept["shares_outstanding"]) == (11.1, 54937216)    # before it was divided again
        assert "filed_stake_percent" not in kept and len(as_filed) == 3

    def test_the_second_call_restates_beside_them(self):
        as_filed = []
        self._read(self.NEWER, as_filed=as_filed)
        before = [dict(f) for f in as_filed]
        res = self._read(self.OLDER, beside=as_filed)
        assert [f["investor_name"] for f in res] == ["Sculptor Capital LP", "Slate Path Capital LP"]   # its own only
        sculptor, slate = res
        assert sculptor["stake_percent"] == pytest.approx(5.9624, abs=0.001) and sculptor["denominator_date"] == "2026-11-16"
        assert (slate["stake_percent"], slate["denominator_date"]) == (9.99, None)
        assert as_filed == before                                                         # judged with, never changed

    def test_alone_the_older_ones_meet_only_each_other(self):
        res = self._read(self.OLDER)
        assert [(f["stake_percent"], f["denominator_date"]) for f in res] == [(6.16, None), (9.99, None)]


def _counts(*counts, asked=None):
    """A day → the issuer's count as of it, as `sec_shares.SharesOverTime.at`
    answers: the newest of ``counts`` dated on or before the day."""
    from app.scraper.sec_shares import SharesOutstanding

    def at(day):
        if asked is not None:
            asked.append(day)
        held = [c for c in counts if c[0] <= day]
        if not held:
            return None
        as_of, total, *rest = max(held, key=lambda c: c[0])
        more = rest[0] if rest else {}
        if any(v is True for v in more.values()):                      # {"foreign": True}
            return SharesOutstanding(float(total), as_of, {}, **more)
        return SharesOutstanding(float(total), as_of, dict(more))      # the classes, or none
    return at


class TestTheIssuersOwnCount:
    """Findings item 254: the issuer counts its own shares, to the share and
    every quarter. Where it says the class's count, that is the class's total
    — as of the class's newest statement, whenever that was."""

    def yarrow(self):
        # the newest statement stands alone: no second holder bears its total out
        return [
            _st("Logos Global Management LP", "2026-11-25", 9.5, 1564350, 16466842, "2026-11-18"),
            _st("Ameriprise Financial, Inc.", "2026-11-16", 8.6, 739538, 8599279, "2026-09-30"),
            _st("Spruce Street Capital LP", "2026-11-13", 6.4, 607382, 9490344, "2026-09-30"),
            _st("Bellevue Group AG", "2026-10-07", 10.6, 1000000, 9433962, "2026-09-10"),
        ]

    COUNTS = (("2026-08-10", 9_400_000), ("2026-11-03", 15_234_944))

    def _run(self, filings, *counts, asked=None):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        _restate_against_newest_denominator(filings, count_at=_counts(*counts, asked=asked))
        return {f["investor_name"].split()[0]: (f["stake_percent"], f["denominator_date"]) for f in filings}

    def test_without_it_a_lone_newest_statement_restates_nobody(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.yarrow()
        _restate_against_newest_denominator(fs)
        # … two older ones agree with each other, which is all there is to go by
        assert [f["denominator_date"] for f in fs] == [None, None, None, "2026-11-13"]

    def test_it_is_the_total_of_every_statement_as_of_an_earlier_day(self):
        got = self._run(self.yarrow(), *self.COUNTS)
        assert got["Ameriprise"] == (pytest.approx(4.8542, abs=0.001), "2026-11-03")     # 739,538 of 15,234,944
        assert got["Spruce"] == (pytest.approx(3.9868, abs=0.001), "2026-11-03")
        assert got["Bellevue"] == (pytest.approx(6.5639, abs=0.001), "2026-11-03")

    def test_a_statement_as_of_a_later_day_keeps_what_it_filed(self):
        assert self._run(self.yarrow(), *self.COUNTS)["Logos"] == (9.5, None)

    def test_what_was_filed_stays_known(self):
        fs = self.yarrow()
        self._run(fs, *self.COUNTS)
        ameriprise = fs[1]
        assert (ameriprise["filed_stake_percent"], ameriprise["shares_outstanding"]) == (8.6, 15_234_944)

    def test_the_day_is_the_statements_as_of_not_its_filing(self):
        # filed after the count, as of before it: it is divided again
        fs = [_st("Ameriprise Financial, Inc.", "2026-11-16", 8.6, 739538, 8599279, "2026-09-30")]
        assert self._run(fs, *self.COUNTS)["Ameriprise"][1] == "2026-11-03"
        # no date of event: the filing day is the day — after the count
        fs = [_st("Ameriprise Financial, Inc.", "2026-11-16", 8.6, 739538, 8599279)]
        assert self._run(fs, ("2026-11-03", 9_000_000))["Ameriprise"] == (8.6, None)

    def test_it_is_asked_for_as_of_the_newest_statement_not_today(self, monkeypatch):
        # nobody has reported on the class since 2022: the count of 2022
        monkeypatch.setattr(_Day, "today", classmethod(lambda cls: cls(2022, 4, 1)))
        fs = [_st("Great Point Partners LLC", "2022-02-14", 6.0, 600000, 10000000, "2021-12-31", total_stated=True),
              _st("Vivo Capital VIII, LLC", "2021-06-11", 5.0, 450000, 9000000, "2021-06-09", total_stated=True)]
        asked = []
        got = self._run(fs, ("2021-05-01", 9_000_000), ("2022-01-31", 12_000_000), ("2026-11-03", 40_000_000), asked=asked)
        assert asked[0] == "2022-02-14"
        assert got["Great"] == (pytest.approx(5.0, abs=0.001), "2022-01-31")
        assert got["Vivo"] == (pytest.approx(3.75, abs=0.001), "2022-01-31")

    def test_a_statement_that_speaks_of_a_later_day_gives_the_total(self):
        fs = [_st("Morgan Stanley", "2026-11-20", 5.0, 800000, 16000000, "2026-11-18", total_stated=True),
              _st("Spruce Street Capital LP", "2026-11-13", 6.4, 607382, 9490344, "2026-09-30", total_stated=True)]
        got = self._run(fs, *self.COUNTS)
        assert got["Spruce"] == (pytest.approx(3.7961, abs=0.001), "2026-11-20")          # of 16,000,000, the statement's

    def test_as_of_the_same_day_the_statement_gives_it(self):
        fs = [_st("Morgan Stanley", "2026-11-20", 5.0, 800000, 16000000, "2026-11-03", total_stated=True),
              _st("Spruce Street Capital LP", "2026-11-13", 6.4, 607382, 9490344, "2026-09-30", total_stated=True)]
        assert self._run(fs, *self.COUNTS)["Spruce"][1] == "2026-11-20"

    def test_a_count_no_report_gives_changes_nothing(self):
        got = self._run(self.yarrow())
        assert [v[1] for v in got.values()] == [None, None, None, "2026-11-13"]         # as without the issuer

    def test_a_split_is_still_not_the_same_shares(self):
        fs = [_st("Orbimed Advisors LLC", "2026-08-05", 10.0, 266306, 2663060, "2026-07-27", total_stated=True)]
        assert self._run(fs, ("2026-08-04", 15_234_944))["Orbimed"] == (10.0, None)

    def test_a_count_holding_shares_still_to_be_issued_takes_none(self):
        fs = [_st("Vivo Opportunity Fund Holdings, L.P.", "2026-10-07", 9.99, 1000000, 10010010, "2026-09-10",
                  unissued_shares=True)]
        assert self._run(fs, *self.COUNTS)["Vivo"] == (9.99, None)

    # ── which count is the class's ───────────────────────────────────

    def strive(self):
        return [_st("Fmr LLC", "2026-11-10", 8.1, 9517000, 117493827, "2026-10-30", cls="Class A Common Stock"),
                _st("Alyeska Investment Group, L.P.", "2026-08-14", 8.54, 6460099, 75645188, "2026-06-30",
                    cls="Class A Common Stock, par value $0.001 per share")]

    def test_a_lettered_class_is_read_by_its_letter(self):
        got = self._run(self.strive(), ("2026-06-01", 85_000_000, {"A": 76_000_000.0, "B": 9_000_000.0}),
                        ("2026-10-25", 127_331_109, {"A": 118_117_620.0, "B": 9_213_489.0}))
        assert got["Alyeska"] == (pytest.approx(5.4692, abs=0.001), "2026-10-25")          # of Class A, not of both

    # the totals below are ones the statements write: nothing but the class decides

    def symbotic(self, softbank_as_of="2026-12-09", vanguard=False):
        fs = [_st("SoftBank Group Corp.", "2026-12-11", 30.4, 39825312, 131004316, softbank_as_of,
                  cls="Class A Common Stock", total_stated=True),
              _st("Baillie Gifford & Co", "2026-02-09", 10.2, 12441000, 121970588, "2025-12-31",
                  cls="Class A Common Stock", total_stated=True)]
        if vanguard:      # Vanguard writes "Common Stock" where the others write "Class A Common Stock"
            fs.append(_st("The Vanguard Group", "2026-01-30", 5.68, 6932158, 122045035, "2025-12-31", total_stated=True))
        return fs

    def test_one_number_for_a_company_with_classes_is_not_the_class(self):
        # Symbotic reports 604,999,625 shares without a class; its Class A is 131 M
        assert self._run(self.symbotic(), ("2026-09-26", 604_999_625))["Baillie"][1] == "2026-12-11"   # SoftBank's total
        # … nor is a number that could be the class's, by its size
        assert self._run(self.symbotic("2026-08-01"), ("2026-09-26", 200_000_000))["Baillie"][1] == "2026-12-11"

    def test_unless_a_holders_own_total_agrees_with_it(self):
        # … a company whose Class A is its only class
        got = self._run(self.symbotic("2026-10-05"), ("2025-11-01", 121_000_000), ("2026-11-26", 131_900_000))
        assert got["Baillie"] == (pytest.approx(9.4321, abs=0.001), "2026-11-26")
        assert got["SoftBank"] == (pytest.approx(30.1936, abs=0.001), "2026-11-26")

    def test_a_holder_agreeing_long_before_does_not_bear_it_out(self):
        fs = [_st("SoftBank Group Corp.", "2026-12-11", 30.4, 39825312, 131004316, "2025-09-01",
                  cls="Class A Common Stock", total_stated=True),
              _st("Baillie Gifford & Co", "2025-02-09", 10.2, 12441000, 121970588, "2024-12-31",
                  cls="Class A Common Stock", total_stated=True)]
        assert self._run(fs, ("2026-11-26", 131_900_000))["Baillie"][1] == "2026-12-11"

    def test_a_holder_of_another_class_does_not_bear_it_out(self):
        fs = [_st("Baillie Gifford & Co", "2026-02-09", 10.2, 12441000, 121970588, "2025-12-31",
                  cls="Class A Common Stock", total_stated=True),
              _st("Richard B. Cohen", "2026-02-05", 20.0, 40000000, 200000000, "2026-01-15",
                  cls="Class V-1 Common Stock", total_stated=True)]
        assert self._run(fs, ("2026-01-20", 200_000_000))["Baillie"] == (10.2, None)

    def test_common_stock_beside_a_lettered_class_is_not_the_whole_company(self):
        assert self._run(self.symbotic(vanguard=True), ("2026-01-20", 200_000_000))["The"] == (5.68, None)
        # alone, "Common Stock" is a company with one class, and its count the class's
        alone = self.symbotic(vanguard=True)[2:]
        assert self._run(alone, ("2026-01-20", 200_000_000))["The"] == (pytest.approx(3.4661, abs=0.001), "2026-01-20")

    def test_a_cover_with_classes_and_a_title_without_a_letter(self):
        vanguard = self.symbotic(vanguard=True)[2:]
        assert self._run(vanguard, ("2026-01-20", 200_000_000, {"A": 131_000_000.0, "B": 69_000_000.0}))["The"] == (5.68, None)
        # the common share the cover counts beside other classes, without a letter
        got = self._run(self.symbotic(vanguard=True)[2:], ("2026-01-20", 200_000_000, {"": 131_000_000.0, "Golden": 12.0}))
        assert got["The"] == (pytest.approx(5.2917, abs=0.001), "2026-01-20")

    # findings item 329: TPG's cover counts Class A, Class B and, without a letter, its non-voting shares

    TPG = ("2026-10-30", 384_898_292, {"A": 167_443_419.0, "": 6_605_963.0, "B": 210_848_910.0})

    def test_the_unlettered_count_beside_a_class_a_is_not_the_common_stock(self):
        from app.scraper.sec_13dg import _issuer_count_of
        at = _counts(self.TPG)
        assert _issuer_count_of(at("2026-11-16"), "Common Stock", True, []) is None          # not the 6,605,963
        assert _issuer_count_of(at("2026-11-16"), "Class A Common Stock", True, []) == 167_443_419.0
        # a holder alone whose total is none of the issuer's counts stays as filed — before, 77 %
        lone = [_st("Capital International Investors", "2026-05-14", 3.3, 5_107_347, 154_768_091, "2026-03-31")]
        assert self._run(lone, self.TPG)["Capital"] == (3.3, None)
        # one whose total IS the non-voting count holds that class
        lone = [_st("Capital International Investors", "2026-11-13", 1.9, 125_000, 6_578_947, "2026-09-30")]
        assert self._run(lone, self.TPG)["Capital"] == (pytest.approx(1.8922, abs=0.001), "2026-10-30")

    def test_a_tracking_stocks_holder_is_divided_by_its_own_series(self):
        """Findings item 350: Linonia's 5,703,902 Series C Liberty Live shares of Liberty Media, 9.0 % as filed,
        stood at 11.51 % — over the two companies' Series A together."""
        live = {"LibertyFormulaOneGroup A": 23_990_946.0, "LibertyFormulaOneGroup B": 2_428_597.0, "LibertyFormulaOneGroup C": 223_627_028.0,
                "LibertyLiveGroup A": 25_571_676.0, "LibertyLiveGroup B": 2_532_960.0, "LibertyLiveGroup C": 63_778_799.0}
        lone = [_st("The Linonia Partnership LP", "2025-10-20", 9.0, 5_703_902, 63_376_689, "2024-09-30",
                    cls="Series C Liberty Live Common Stock, par value $0.01")]
        assert self._run(lone, ("2025-07-31", 341_930_006, live))["The"] == (pytest.approx(8.9433, abs=0.001), "2025-07-31")
        # … and where the cover letters the classes, by the letter of the series
        lone = [_st("The Linonia Partnership LP", "2026-09-18", 9.2, 5_871_505, 63_820_707, "2025-12-15",
                    cls="Series C Liberty Live Group common stock, par value $0.01 per share")]
        got = self._run(lone, ("2026-07-31", 92_005_376, {"A": 25_573_685.0, "B": 2_530_951.0, "C": 63_900_740.0}))
        assert got["The"] == (pytest.approx(9.1885, abs=0.0005), "2026-07-31")

    def test_there_a_holders_own_total_says_which_count_it_is(self):
        # Wellington's "Common Stock" total agrees with Class A's count: the same shares
        fs = [_st("Wellington Management Group LLP", "2026-11-16", 12.5, 20_930_000, 167_440_000, "2026-10-31"),
              _st("Capital International Investors", "2026-05-14", 3.3, 5_107_347, 154_768_091, "2026-03-31")]
        got = self._run(fs, self.TPG)
        assert got["Capital"] == (pytest.approx(3.0502, abs=0.001), "2026-10-30")

    def test_without_a_class_a_the_unlettered_count_is_the_common_stock(self):
        # Astronics counts "Common Stock" and Class B
        astronics = ("2026-11-05", 43_126_709, {"": 37_622_640.0, "B": 5_504_069.0})
        lone = [_st("BlackRock Inc.", "2026-11-12", 7.1, 2_600_000, 36_619_718, "2026-09-30")]
        assert self._run(lone, astronics)["BlackRock"] == (pytest.approx(6.9107, abs=0.001), "2026-11-05")

    # findings item 318: Amplitude's cover counts 104,103,514 Class A and 23,394,442 Class B shares

    AMPLITUDE = ("2026-11-02", 127_497_956, {"A": 104_103_514.0, "B": 23_394_442.0})

    def amplitude(self, witness):
        return [_st("Vanguard Portfolio Management", "2026-11-10", 6.0, 6250330, 104172167, "2026-09-30"), witness]

    VAGUE = ("AllianceBernstein L.P.", "2026-08-14", 0.3, 317600, 105866667, "2026-06-30")

    def test_a_holder_whose_numbers_allow_any_total_does_not_bear_it_out(self):
        # "0.3 %" of 317,600 shares is 90.7 M to 127.0 M: within the slack of the two classes together —
        # and "0.4 %" of 460,000 is 102 M to 131 M: neither says which count it is of
        fs = [_st(*self.VAGUE), _st("Wellington Management Group LLP", "2026-11-10", 0.4, 460000, 115000000, "2026-09-30")]
        got = self._run(fs, self.AMPLITUDE)
        assert got["AllianceBernstein"] == (0.3, None) and got["Wellington"] == (0.4, None)     # not 0.25 %

    def test_a_vague_holder_in_reach_of_one_count_alone_says_which(self):
        # findings item 322: "6.0 %" of 6,250,330 is 96 M to 114 M — no total, but of the issuer's
        # three counts only Class A's 104.1 M; the table pass reads no holder with an exact percent
        got = self._run(self.amplitude(_st(*self.VAGUE)), self.AMPLITUDE)
        assert got["Vanguard"] == (pytest.approx(6.0039, abs=0.001), "2026-11-02")
        assert got["AllianceBernstein"] == (pytest.approx(0.3051, abs=0.001), "2026-11-02")     # the same title

    def test_a_count_within_a_tenth_of_another_is_not_told_apart(self):
        # the two classes together only 6 % above Class A: "6.0 %" is in reach of A alone by a
        # margin no rounding should decide
        near = ("2026-11-02", 121_000_000, {"A": 104_103_514.0, "B": 16_896_486.0})
        got = self._run(self.amplitude(_st(*self.VAGUE)), near)
        assert got["Vanguard"] == (6.0, None)

    def test_one_count_has_nothing_to_be_told_apart_from(self):
        # a lettered class elsewhere on the issuer, a report with one number (Symbotic's 604,999,625):
        # a vague holder agrees with anything (item 282) and bears nothing out
        fs = self.amplitude(_st("Battery Ventures", "2026-08-14", 1.6, 1587632, 99227000, "2026-06-30",
                                cls="Class B Common Stock"))
        assert self._run(fs, ("2026-11-02", 104_103_514))["Vanguard"] == (6.0, None)

    def test_one_whose_numbers_say_a_total_does(self):
        exact = _st("AllianceBernstein L.P.", "2026-08-14", 5.34, 5559000, 104101124, "2026-06-30")
        got = self._run(self.amplitude(exact), self.AMPLITUDE)
        assert got["Vanguard"] == (pytest.approx(6.0039, abs=0.001), "2026-11-02")               # of Class A

    def test_a_20f_filers_count_is_not_taken(self):
        def altria():
            return [_st("Altria Group, Inc.", "2026-02-09", 10.0, 1000000, 10000000, "2025-12-31",
                        cls="Ordinary Shares", total_stated=True)]
        assert self._run(altria(), ("2026-01-31", 12_000_000))["Altria"][1] == "2026-01-31"      # a 10-K filer's is
        assert self._run(altria(), ("2026-01-31", 12_000_000, {"foreign": True}))["Altria"] == (10.0, None)
        assert self._run(altria(), ("2026-01-31", 12_000_000, {"underlying": True}))["Altria"] == (10.0, None)

    def test_a_preferred_class_has_no_count_of_the_issuers(self):
        fs = [_st("Jacobs Private Equity II, LLC", "2026-02-09", 10.0, 1000000, 10000000, "2025-12-31",
                  cls="Series A Convertible Preferred Stock", total_stated=True)]
        assert self._run(fs, ("2026-01-31", 10_100_000))["Jacobs"] == (10.0, None)      # whatever it agrees with

    # ── a total worked back, held against the issuer's own counts ────

    def neighborhood(self):
        return [_st("Mitchell A. Rosen", "2026-11-13", 3.5, 3852739, 110078257, "2026-09-30"),
                _st("Amplify Investments, LLC", "2026-11-09", 7.4, 7019964, 94864378, "2026-09-30")]

    def test_two_holders_who_read_two_reports_do_not_contradict_each_other(self):
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        fs = self.neighborhood() + [_st("Morgan Stanley", "2026-11-20", 0.5, 550391, 110078200, "2026-11-18",
                                        total_stated=True)]
        _restate_against_newest_denominator(fs)                       # without the issuer: Rosen's says another measure
        assert fs[1]["denominator_date"] is None
        got = self._run(self.neighborhood(), ("2026-08-05", 94_864_000), ("2026-11-03", 110_017_208))
        assert got["Amplify"] == (pytest.approx(6.3808, abs=0.001), "2026-11-03")

    def test_a_total_between_the_report_before_and_the_one_after(self):
        # Nantahala's 77.7 M of Verastem: 66.8 M in the 10-Q before, 87.8 M in the 10-K after
        fs = [_st("State Street Corporation", "2026-03-10", 4.4, 3865000, 87840909, "2026-03-05", total_stated=True),
              _st("Nantahala Capital Management, LLC", "2026-02-13", 4.72, 3669328, 77740000, "2025-12-31")]
        got = self._run(fs, ("2025-11-03", 66_776_006), ("2026-02-27", 87_835_106))
        assert got["Nantahala"][1] == "2026-03-10"
        # … and without the report after, it is none of the issuer's counts

    def test_a_total_the_issuer_never_counted_is_another_measure(self):
        # Elon Musk's 13.3 bn of SpaceX: no count of its Class A, then or since — and no second holder near
        a = {"A": 8_246_541_218.0, "B": 5_334_522_491.0}
        fs = [_st("Antonio J. Gracias", "2026-11-16", 5.5, 457616541, 8320300745, "2026-11-10", cls="Class A Common Stock",
                  total_stated=True),
              _st("Elon R. Musk", "2026-07-20", 48.4, 6418547515, 13261461808, "2026-07-15", cls="Class A Common Stock")]
        got = self._run(fs, ("2026-07-01", 13_000_000_000, {"A": 7_700_000_000.0, "B": 5_300_000_000.0}),
                        ("2026-10-15", 13_581_063_709, a))
        assert got["Elon"] == (48.4, None)
        from app.scraper.sec_13dg import _restate_against_newest_denominator
        alone = [dict(f) for f in fs]
        for f in alone:
            f.pop("filed_stake_percent", None)
        _restate_against_newest_denominator(alone)                    # without the issuer nothing says so
        assert alone[1]["denominator_date"] == "2026-11-16"

    def test_a_total_the_statement_writes_is_not_held_against_them(self):
        fs = [_st("Antonio J. Gracias", "2026-11-16", 5.5, 800000, 16000000, "2026-11-10", total_stated=True),
              _st("Great Point Partners LLC", "2026-07-20", 10.0, 1300000, 13000000, "2026-07-15", total_stated=True)]
        got = self._run(fs, ("2026-07-01", 9_000_000), ("2026-10-15", 9_100_000))
        assert got["Great"][1] == "2026-11-16"


class TestTheReaderAsksTheIssuer:
    """Findings item 254: every reading of an issuer's statements asks for
    the issuer's counts — the scrape and both calls of the table pass."""

    def test_the_issuers_counts_reach_the_restatement(self, monkeypatch):
        from app.scraper import sec_13dg
        asked = []
        monkeypatch.setattr(sec_13dg, "_issuer_counts",
                            lambda cik: asked.append(cik) or _counts(*TestTheIssuersOwnCount.COUNTS))
        res = TestStatementsReadInTwoCalls()._read(
            [_st("Ameriprise Financial, Inc.", "2026-11-16", 8.6, 739538, 8599279, "2026-09-30")])
        assert asked == ["0000895419"]
        assert res[0]["denominator_date"] == "2026-11-03" and res[0]["stake_percent"] == pytest.approx(4.8542, abs=0.001)

    def test_the_counts_are_the_issuers_over_time(self, monkeypatch):
        from app.scraper import sec_13dg, sec_shares
        made = []
        monkeypatch.undo()
        monkeypatch.setattr(sec_shares.SharesOverTime, "__init__", lambda self, cik: made.append(cik))
        at = sec_13dg._issuer_counts("895419")
        assert made == ["0000895419"] and at.__func__ is sec_shares.SharesOverTime.at


class TestAReverseSplitMaskedByAnIssue:
    """Findings item 332: Fulcrum Therapeutics reversed its shares 1-for-30 on
    2026-12-14 and issued 48.3 M new ones four days later — 76.4 M before,
    51.0 M after, two thirds of the old count and inside the two-fold rule.
    Its holders of before the split were divided by the new total: EcoR1's
    8.9 % read 13.34 % and is 0.45 %. The statements as filed."""

    def _fulcrum(self):
        return [_st("Foresite Capital Fund VI LP", "2026-12-21", 9.2, 4691584, 50995478, total_stated=True),
                _st("EcoR1 Capital, LLC", "2026-11-16", 8.9, 6803785, 76447022),
                _st("Nantahala Capital Management, LLC", "2026-11-13", 8.62, 6575352, 76280186),
                _st("BlackRock, Inc.", "2026-07-28", 7.2, 4802880, 66706667),
                _st("Adage Capital Management, L.P.", "2025-11-13", 4.5, 2432000, 54044444)]

    @staticmethod
    def _reported(*days):
        return lambda after, until: next((d for d in sorted(days) if after < d <= until), None)

    def _restate(self, filings, *days, **kwargs):
        from app.scraper import sec_13dg
        sec_13dg._restate_against_newest_denominator(filings, rights_changed=self._reported(*days), **kwargs)
        return {f["investor_name"].split()[0]: (f["stake_percent"], f.get("denominator_date")) for f in filings}

    def test_no_statement_from_before_the_8k_is_restated(self):
        # also BlackRock's (the total fell by 23.6 % since) and Adage's (by 5.6 %): old shares all the same
        assert self._restate(self._fulcrum(), "2026-12-18") == {
            "Foresite": (9.2, None), "EcoR1": (8.9, None), "Nantahala": (8.62, None), "BlackRock,": (7.2, None),
            "Adage": (4.5, None)}

    def test_without_the_8k_the_fallen_total_is_a_buy_back(self):
        got = self._restate(self._fulcrum())
        assert got["EcoR1"] == (pytest.approx(13.3419, abs=0.001), "2026-12-21")
        assert got["Adage"] == (pytest.approx(4.7691, abs=0.001), "2026-12-21")

    def test_nobody_to_ask_is_as_before(self):
        from app.scraper import sec_13dg
        fs = self._fulcrum()
        sec_13dg._restate_against_newest_denominator(fs)
        assert fs[1]["stake_percent"] == pytest.approx(13.3419, abs=0.001)

    def test_an_8k_beside_a_total_that_fell_by_less_than_a_quarter_is_none(self):
        # Dine Brands: bought back a fifth, amended its charter in between
        fs = self._fulcrum()[:1] + self._fulcrum()[3:]            # BlackRock (-23.6 %) and Adage only
        got = self._restate(fs, "2026-12-18")
        assert got["BlackRock,"] == (pytest.approx(9.4182, abs=0.001), "2026-12-21")
        assert got["Adage"][1] == "2026-12-21"

    def test_exactly_a_quarter_counts(self):
        fs = [_st("Foresite Capital Fund VI LP", "2026-12-21", 9.2, 6900000, 75000000, total_stated=True),
              _st("EcoR1 Capital, LLC", "2026-11-16", 8.9, 8900000, 100000000)]
        assert self._restate(fs, "2026-12-18")["EcoR1"] == (8.9, None)

    def test_a_fall_since_a_statement_of_long_before_the_8k_is_a_buy_back(self):
        # VeriSign: Lone Pine's total of 2014 beside a charter amendment of 2025
        fs = self._fulcrum()[:2]
        fs[1]["file_date"] = "2025-12-17"                          # a year and a day before the 8-K
        assert self._restate(fs, "2026-12-18")["EcoR1"][1] == "2026-12-21"
        fs = self._fulcrum()[:2]
        fs[1]["file_date"] = "2025-12-18"                          # a year
        assert self._restate(fs, "2026-12-18")["EcoR1"] == (8.9, None)

    def test_a_statement_filed_after_the_8k_counts_the_new_shares(self):
        fs = self._fulcrum() + [_st("Tang Capital Management, LLC", "2026-12-19", 0.5, 243196, 48639200)]
        got = self._restate(fs, "2026-12-18")
        assert got["Tang"] == (pytest.approx(0.4769, abs=0.001), "2026-12-21") and got["EcoR1"] == (8.9, None)

    def test_an_8k_filed_before_the_statement_or_after_the_total_is_not_between(self):
        assert self._restate(self._fulcrum()[:2], "2026-11-16", "2026-12-22")["EcoR1"][1] == "2026-12-21"
        assert self._restate(self._fulcrum()[:2], "2026-11-17")["EcoR1"] == (8.9, None)
        assert self._restate(self._fulcrum()[:2], "2026-12-21")["EcoR1"] == (8.9, None)

    def test_another_class_keeps_its_own_total(self):
        fs = self._fulcrum()[:2] + [_st("A Holder", "2026-12-20", 10.0, 1000000, 10000000, cls="Class B Common Stock", total_stated=True),
                                    _st("B Holder", "2026-11-16", 9.0, 990000, 11000000, cls="Class B Common Stock")]
        got = self._restate(fs, "2026-12-18")
        assert got["B"] == (pytest.approx(9.9, abs=0.001), "2026-12-20") and got["EcoR1"] == (8.9, None)

    def test_the_held_shares_and_a_known_split_stay_too(self):
        base = dict(unissued_shares=True, held_shares=6000000, held_percent=7.9)
        fs = self._fulcrum()[:2] + [_st("Renesas", "2026-11-10", 8.9, 6803785, 76447022, **base),
                                    _st("Wolf", "2026-11-10", 8.9, 6803785, 76447022, unissued_shares=True, unissued_count=803785)]
        self._restate(fs, "2026-12-18")
        assert fs[2]["held_percent"] == 7.9 and (fs[3]["stake_percent"], fs[3]["denominator_date"]) == (8.9, None)
        fs = self._fulcrum()[:1] + [_st("Renesas", "2026-11-10", 8.9, 6803785, 76447022, **base),
                                    _st("Wolf", "2026-11-10", 8.9, 6803785, 76447022, unissued_shares=True, unissued_count=803785)]
        self._restate(fs, "2026-12-18")       # no plain statement shows the fall: as before
        assert fs[1]["held_percent"] == pytest.approx(11.7658, abs=0.001) and fs[2]["denominator_date"] == "2026-12-21"

    def test_the_issuers_own_count_is_a_total_like_any(self):
        counts = (("2026-11-08", 76381948), ("2026-12-19", 50878942))
        late = _st("Tang Capital Management, LLC", "2026-12-20", 0.5, 243196, 48639200)
        got = self._restate([late] + self._fulcrum()[1:2], count_at=_counts(*counts))
        assert got["EcoR1"] == (pytest.approx(13.3726, abs=0.001), "2026-12-19")       # the defect, by the issuer's count
        got = self._restate([late] + self._fulcrum()[1:2], "2026-12-18", count_at=_counts(*counts))
        assert got["EcoR1"] == (8.9, None)
        # … and the issuer's count is of a day, so a statement is judged by the day ITS numbers are of:
        # filed the day after the 8-K, as of 30 September, it still counts the old shares
        slow = _st("EcoR1 Capital, LLC", "2026-12-19", 8.9, 6803785, 76447022, "2026-09-30")
        counts = (("2026-06-30", 76000000), *counts)
        assert self._restate([late, dict(slow)], count_at=_counts(*counts))["EcoR1"][1] == "2026-12-19"
        assert self._restate([late, slow], "2026-12-18", count_at=_counts(*counts))["EcoR1"] == (8.9, None)


class TestTheIssuers8KsOnItsHoldersRights:
    """Findings item 332: the 8-Ks with item 3.03, from the filer record."""

    RECORD = {"filings": {"recent": {
        "form": ["8-K", "10-Q", "8-K", "8-K/A", "8-K", "4"],
        "filingDate": ["2026-12-18", "2026-11-08", "2026-10-01", "2026-06-02", "2026-03-03", "2026-02-02"],
        "items": ["1.01,2.01,3.03,5.03,9.01", "", "5.02,9.01", "3.03", "13.03,3.031", "3.03"]}}}

    def _between(self, monkeypatch, record=None, asked=None):
        from app.scraper import sec_13dg, sec_client
        monkeypatch.undo()                                          # the conftest's stub of the function under test

        def submissions(cik):
            if asked is not None:
                asked.append(cik)
            if isinstance(record, Exception):
                raise record
            return self.RECORD if record is None else record
        monkeypatch.setattr(sec_client, "_submissions", submissions)
        return sec_13dg._rights_changes("1680581")

    def test_the_day_of_an_8k_with_the_item_between_the_two_days(self, monkeypatch):
        between = self._between(monkeypatch)
        assert between("2026-11-16", "2026-12-21") == "2026-12-18"
        assert between("2026-12-17", "2026-12-18") == "2026-12-18"   # on the total's day
        assert between("2026-12-18", "2026-12-21") is None           # after it only
        assert between("2026-06-02", "2026-12-17") is None           # other items, other forms, "13.03"
        assert between("2026-01-01", "2026-12-17") == "2026-06-02"   # an amended 8-K is one

    def test_the_record_is_read_once_and_only_when_asked(self, monkeypatch):
        asked = []
        between = self._between(monkeypatch, asked=asked)
        assert asked == []
        between("2026-11-16", "2026-12-21"), between("2026-01-01", "2026-12-21")
        assert asked == ["0001680581"]

    def test_a_record_that_does_not_answer_says_nothing(self, monkeypatch):
        import httpx
        between = self._between(monkeypatch, record=httpx.ReadTimeout("slow"))
        assert between("2026-11-16", "2026-12-21") is None

    def test_a_record_without_filings_says_nothing(self, monkeypatch):
        assert self._between(monkeypatch, record={})("2026-11-16", "2026-12-21") is None

    def test_the_reader_asks_for_the_issuers_8ks(self, monkeypatch):
        from app.scraper import sec_13dg
        asked = []
        monkeypatch.setattr(sec_13dg, "_rights_changes",
                            lambda cik: asked.append(cik) or TestAReverseSplitMaskedByAnIssue._reported("2026-12-18"))
        res = TestStatementsReadInTwoCalls()._read(TestAReverseSplitMaskedByAnIssue()._fulcrum()[:2])
        assert asked == ["0000895419"]
        assert {f["investor_name"].split()[0]: f["stake_percent"] for f in res} == {"Foresite": 9.2, "EcoR1": 8.9}


class TestTheStatementsAnAmendmentContinuesReachTheResult:
    """Findings item 335: the filing days an amendment says it continues
    (`sec_13dg_text.continued_days`) come back on the filing, from a structured
    schedule and from an old cover alike — the writer finds the group by them."""

    NOTE = ("This Amendment No. 9 amends the Schedule 13D originally filed on June 17, 2022, as amended by "
            "Amendment No. 8 to the Schedule 13D filed on February 23, 2024.")

    def _structured(self, form):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = TestStructuredScrapeEndToEnd.ATOM.replace("SCHEDULE 13G", form).replace(
            "0002100119-26-000139", "0001193125-26-226626")
        url = "https://www.sec.gov/Archives/edgar/data/1668717/000119312526226626/primary_doc.xml"
        doc = _fixture("13da_brc_abinbev_2026.xml").replace("</amendmentNo>", f"</amendmentNo><x>{self.NOTE}</x>", 1)
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, {url: doc})), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]), \
             patch.object(sec_filer, "fetch_filer_name", return_value="BRC S.a.R.L."):
            return sec_13dg.fetch_ownership_filings("Anheuser-Busch InBev SA/NV", "1668717")

    def test_from_a_structured_schedule(self):
        res = self._structured("SCHEDULE 13D/A")
        assert res and all(r["continues"] == ["2022-06-17", "2024-02-23"] for r in res)
        assert {r["amendment_no"] for r in res} == {8}          # the field's (item 383), not the one the note speaks of

    def test_an_original_schedule_continues_nothing(self):
        res = self._structured("SCHEDULE 13D")
        assert res and all(r["continues"] == [] for r in res)

    def _cover(self, form):
        from unittest.mock import patch
        from app.scraper import sec_13dg, sec_client, sec_filer
        atom = f"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
          <entry><category term="{form}"/><content type="text/xml">
            <filing-href>https://x.test/good.htm</filing-href><filing-date>2024-01-01</filing-date>
            <accession-number>0000000999-24-000002</accession-number><file-number>005-00001</file-number></content></entry></feed>"""
        pages = {"https://x.test/good.htm": ('<span class="companyName">Acme Capital (Filed by)</span>'
                                             '<a href="x">CIK=0000000555</a><table><tr><td>'
                                             '<a href="/Archives/edgar/data/1/good.htm">d</a></td>'
                                             f'<td>{form}</td></tr></table>'),
                 "https://www.sec.gov/Archives/edgar/data/1/good.htm":
                     "Embraer S.A. (Name of Issuer) PERCENT OF CLASS REPRESENTED BY AMOUNT IN ROW 11 9.9% " + self.NOTE}
        with patch.object(sec_client, "_get_text", side_effect=_serve(atom, pages)), \
             patch.object(sec_filer, "fetch_former_names", return_value=[]):
            return sec_13dg.fetch_ownership_filings("Embraer", "1355444")

    def test_from_an_old_cover(self):
        [filing] = self._cover("SC 13D/A")
        assert (filing["stake_percent"], filing["continues"], filing["amendment_no"]) == (9.9, ["2022-06-17", "2024-02-23"], 9)

    def test_an_old_original_continues_nothing(self):
        [filing] = self._cover("SC 13D")
        assert (filing["continues"], filing["amendment_no"]) == ([], None)
