"""What a company reported as completed, from EDGAR's index (`app/scraper/sec_deals.py`,
findings items 257 and 309). EDGAR is the outside world: the filer record,
the index pages and the 8-K are given."""
import pytest

from app import share_deals
from app.scraper import sec_client, sec_deals

SKYWORKS = "0000004127"
QORVO = ("0001604778", "Qorvo, Inc.")


def _index(*blocks):
    """An index page naming these (name, role, cik) companies."""
    return "".join(
        f'<div class="companyInfo"><span class="companyName">{name} ({role})\n <acronym title="Central Index Key">CIK'
        f'</acronym>: <a href="/cgi-bin/browse-edgar?action=getcompany&amp;CIK={cik}">{cik} (see all)</a></span></div>'
        for name, role, cik in blocks)


class _Edgar:
    def __init__(self, monkeypatch, filings, pages, name="SKYWORKS SOLUTIONS, INC.", former=()):
        """filings: (form, day, items, accession, document); pages: accession or document → text."""
        self.asked = []
        cols = list(zip(*filings)) if filings else [[], [], [], [], []]
        record = {"name": name, "formerNames": [{"name": n} for n in former],
                  "filings": {"recent": dict(zip(("form", "filingDate", "items", "accessionNumber", "primaryDocument"),
                                                 map(list, cols)))}}
        monkeypatch.setattr(sec_client, "_submissions", lambda cik: record)

        def get_text(url, params=None):
            self.asked.append(url)
            return next(text for key, text in pages.items() if key in url)
        monkeypatch.setattr(sec_client, "_get_text", get_text)


K8 = ("8-K", "2026-10-05", "2.01,5.02,9.01", "0000004127-26-000050", "swks-8k.htm")
BOTH = _index(("SKYWORKS SOLUTIONS, INC.", "Filed by", SKYWORKS), ("Qorvo, Inc.", "Subject", QORVO[0]))
SELF = _index(("SKYWORKS SOLUTIONS, INC.", "Filed by", SKYWORKS), ("SKYWORKS SOLUTIONS, INC.", "Subject", SKYWORKS))
TEXT = "<p>On October 1, 2026, Skyworks completed its combination with <b>Qorvo</b>, Inc.</p>"


def _deals(cik=SKYWORKS, after="2026-09-30", until="2026-10-30"):
    return [share_deals.parse(e) for e in sec_deals.completed(cik, after, until)]


class TestTheIndexPage:
    def test_every_company_with_its_cik_whichever_filed(self):
        assert sec_deals.parties(BOTH) == [(SKYWORKS, "SKYWORKS SOLUTIONS, INC."), QORVO]

    def test_a_name_with_brackets_and_an_entity(self):
        page = _index(("Caledonia (Private) Investments &amp; Co", "Filed by", "1234"))
        assert sec_deals.parties(page) == [("0000001234", "Caledonia (Private) Investments & Co")]

    def test_a_company_named_twice_is_one(self):
        assert sec_deals.parties(SELF) == [(SKYWORKS, "SKYWORKS SOLUTIONS, INC.")]

    def test_who_filed_it_is_not_the_company_it_is_about(self):
        assert sec_deals.filers(BOTH) == {SKYWORKS}
        assert sec_deals.filers(SELF) == {SKYWORKS}                  # about itself
        assert sec_deals.filers(_index(("Qorvo, Inc.", "Filer", "1604778"))) == {QORVO[0]}
        assert sec_deals.filers(_index(("Qorvo, Inc.", "Subject", QORVO[0]))) == sec_deals.filers("") == set()


class TestWhatNamesACompany:
    @pytest.mark.parametrize("name, text, named", [
        ("Qorvo, Inc.", "the merger with qorvo closed", True),
        ("PACIFIC PREMIER BANCORP INC", "pacific premier bancorp, inc. merged", True),
        ("PACIFIC PREMIER BANCORP INC", "premier pacific", False),
        ("Mr. Cooper Group Inc.", "acquired mr. cooper group", True),
        # an 8-K says "Interpublic" or "IPG", never "Interpublic Companies"
        ("INTERPUBLIC GROUP OF COMPANIES, INC.", "the interpublic group of companies", True),
        ("INTERPUBLIC GROUP OF COMPANIES, INC.", "interpublic's stockholders", True),
        ("The Brand House Collective, Inc.", "brand house collective", True),
        ("Qorvo, Inc.", "qorvonics ltd", False),                      # a whole word
        ("Qorvo, Inc.", "the preqorvo era", False),
        ("ESSA Bancorp, Inc.", "essa   bancorp", True),
        ("Holdings Group Inc", "holdings group inc", False),          # legal forms only
        ("AB Corp", "ab corp", False),                                # too short to mean anything
    ])
    def test_its_first_words_as_whole_words(self, name, text, named):
        assert sec_deals._names(text, name) is named


class TestCompleted:
    def test_a_share_merger_names_the_other_company(self, monkeypatch):
        edgar = _Edgar(monkeypatch, [K8, ("425", "2026-10-01", "", "0000004127-26-000041", "c.htm")],
                       {"000041-index": BOTH, "swks-8k.htm": TEXT})
        assert _deals() == [{"day": "2026-10-05", "kind": "share_merger", "other_cik": QORVO[0], "other_name": QORVO[1],
                             "source_url": "https://www.sec.gov/Archives/edgar/data/4127/000000412726000050/"
                                           "0000004127-26-000050-index.htm"}]
        assert len(edgar.asked) == 2                                   # the 8-K and one index page

    def test_the_newest_communications_are_read_until_one_names_another_company(self, monkeypatch):
        # MasterBrand's and Waters' first Form 425 name only themselves
        edgar = _Edgar(monkeypatch, [K8, ("425", "2026-10-01", "", "0000004127-26-000041", "c.htm"),
                                     ("425", "2026-09-20", "", "0001604778-26-000007", "d.htm")],
                       {"000041-index": SELF, "000007-index": BOTH, "swks-8k.htm": TEXT})
        assert [d["other_name"] for d in _deals()] == ["Qorvo, Inc."]
        assert len(edgar.asked) == 3

    def test_no_more_index_pages_than_the_limit(self, monkeypatch):
        many = [("425", f"2026-09-{d:02d}", "", f"0000004127-26-0001{d:02d}", "c.htm") for d in range(1, 11)]
        edgar = _Edgar(monkeypatch, [K8, *many], {"-index": SELF, "swks-8k.htm": TEXT})
        assert [d["kind"] for d in _deals()] == ["completion"]
        assert len(edgar.asked) == 1 + sec_deals.MAX_INDEXES

    def test_an_8k_that_does_not_name_the_other_party_is_a_plain_completion(self, monkeypatch):
        # QXO: a share merger pending while a cash purchase closes
        _Edgar(monkeypatch, [K8, ("425", "2026-10-01", "", "0000004127-26-000041", "c.htm")],
               {"000041-index": BOTH, "swks-8k.htm": "<p>completed the purchase of Beacon Roofing</p>"})
        assert [(d["kind"], d["other_name"]) for d in _deals()] == [("completion", None)]

    def test_without_merger_communications_nothing_else_is_read(self, monkeypatch):
        # Royal Gold: foreign targets, no Form 425
        edgar = _Edgar(monkeypatch, [K8], {})
        assert [(d["kind"], d["day"]) for d in _deals()] == [("completion", "2026-10-05")]
        assert edgar.asked == []

    def test_communications_long_before_or_after_the_completion_are_not_its(self, monkeypatch):
        edgar = _Edgar(monkeypatch, [K8, ("425", "2026-10-06", "", "0000004127-26-000060", "c.htm"),
                                     ("425", "2025-01-01", "", "0000004127-25-000001", "c.htm")], {})
        assert [d["kind"] for d in _deals()] == ["completion"]
        assert edgar.asked == []

    @pytest.mark.parametrize("filing", [("8-K", "2026-10-05", "5.02,9.01", "a", "k.htm"),       # no completion
                                        ("10-Q", "2026-10-05", "2.01", "a", "k.htm"),
                                        ("8-K", "2026-09-30", "2.01", "a", "k.htm"),            # the statements' day
                                        ("8-K", "2026-10-31", "2.01", "a", "k.htm")])           # after the total
    def test_only_a_completion_reported_inside_the_window(self, monkeypatch, filing):
        _Edgar(monkeypatch, [filing], {})
        assert _deals() == []

    def test_the_total_s_day_is_inside(self, monkeypatch):
        _Edgar(monkeypatch, [("8-K", "2026-10-30", "2.01", "0000004127-26-000070", "")], {})
        assert [d["day"] for d in _deals()] == ["2026-10-30"]

    def test_a_party_the_company_s_own_name_passes_for_is_nobody(self, monkeypatch):
        # USA Rare Earth, Inc. and the private "USA Rare Earth, LLC" it took its name from
        page = _index(("USA Rare Earth, Inc.", "Filed by", SKYWORKS), ("USA Rare Earth, LLC", "Subject", "2000000"))
        _Edgar(monkeypatch, [K8, ("425", "2026-10-01", "", "0000004127-26-000041", "c.htm")],
               {"000041-index": page, "swks-8k.htm": "USA Rare Earth completed a purchase"},
               name="USA Rare Earth, Inc.", former=("Inflection Point Acquisition Corp. II",))
        assert [(d["kind"], d["other_name"]) for d in _deals()] == [("completion", None)]

    def test_the_company_itself_is_never_the_other_party_whatever_the_page_calls_it(self, monkeypatch):
        # the index page may name the company as it was called when it filed
        page = _index(("Asset Entities Inc.", "Filed by", SKYWORKS), ("Asset Entities Inc.", "Subject", SKYWORKS))
        _Edgar(monkeypatch, [K8, ("425", "2026-10-01", "", "0000004127-26-000041", "c.htm")],
               {"000041-index": page, "swks-8k.htm": "Asset Entities completed its merger"}, name="Strive, Inc.")
        assert [(d["kind"], d["other_name"]) for d in _deals()] == [("completion", None)]

    def test_a_former_name_of_the_company_is_its_own_too(self, monkeypatch):
        page = _index(("Jade Biosciences, Inc.", "Filed by", SKYWORKS), ("Aerovate Therapeutics, Inc.", "Subject", "2000000"))
        _Edgar(monkeypatch, [K8, ("425", "2026-10-01", "", "0000004127-26-000041", "c.htm")],
               {"000041-index": page, "swks-8k.htm": "Aerovate Therapeutics changed its name"},
               name="Jade Biosciences, Inc.", former=("Aerovate Therapeutics, Inc.",))
        assert [(d["kind"], d["other_name"]) for d in _deals()] == [("completion", None)]

    def test_a_second_8k_of_the_same_days_repeats_the_merger(self, monkeypatch):
        # Rocket + Redfin: 30 June and 1 July
        again = ("8-K", "2026-10-06", "2.01", "0000004127-26-000051", "swks-8k.htm")
        _Edgar(monkeypatch, [K8, again, ("425", "2026-10-01", "", "0000004127-26-000041", "c.htm")],
               {"000041-index": BOTH, "swks-8k.htm": TEXT})
        assert [(d["day"], d["other_name"]) for d in _deals()] == [("2026-10-05", "Qorvo, Inc.")]

    def test_a_much_later_8k_naming_it_is_another_completion(self, monkeypatch):
        later = ("8-K", "2026-12-01", "2.01", "0000004127-26-000090", "swks-8k.htm")
        _Edgar(monkeypatch, [K8, later, ("425", "2026-10-01", "", "0000004127-26-000041", "c.htm")],
               {"000041-index": BOTH, "swks-8k.htm": TEXT})
        assert [(d["day"], d["kind"]) for d in _deals(until="2026-12-31")] == [("2026-10-05", "share_merger"),
                                                                              ("2026-12-01", "completion")]


class TestTheWindow:
    def test_from_the_earliest_statement_to_the_last_total_that_rose(self):
        totals = [{"as_of": "2026-10-30", "rise_percent": 56.1, "statements_from": "2026-09-30"},
                  {"as_of": "2026-11-30", "rise_percent": 30.0, "statements_from": "2026-06-30"},
                  {"as_of": "2026-12-15", "rise_percent": None, "statements_from": None}]
        assert sec_deals._window(totals) == ("2026-06-30", "2026-11-30")

    def test_no_notable_rise_no_window(self):
        assert sec_deals._window([{"as_of": "2026-10-30", "rise_percent": None, "statements_from": None}]) is None


class TestTheHoldingsWindows:
    def test_an_issuer_s_holdings_span_one_window(self, monkeypatch):
        rows = [{"id": "sec:1", "filed": 4.9, "now": 3.5, "event_day": "2026-03-31", "filed_day": "2026-05-10", "total_day": "2026-11-04"},
                {"id": "sec:1", "filed": 6.0, "now": 4.0, "event_day": None, "filed_day": "2025-11-14T00:00:00", "total_day": "2026-10-20"},
                {"id": "sec:1", "filed": 7.0, "now": 5.0, "event_day": "2026-06-30", "filed_day": None, "total_day": "2026-10-25"},
                {"id": "sec:1", "filed": 5.0, "now": 4.9, "event_day": "2024-01-01", "filed_day": None, "total_day": "2026-12-01"},   # + 2 %
                {"id": "sec:2", "filed": 9.0, "now": 5.0, "event_day": None, "filed_day": None, "total_day": "2026-11-04"},           # undated
                # "0.1 %" may have been 0.05: no rise, and no issuer to ask EDGAR about (findings item 317)
                {"id": "sec:1", "filed": 0.1, "now": 0.0718, "event_day": "2023-01-01", "filed_day": None, "total_day": "2026-12-20"},
                {"id": "sec:3", "filed": 0.3, "now": 0.2491, "event_day": "2026-06-30", "filed_day": None, "total_day": "2026-11-02"}]
        monkeypatch.setattr("app.db.arcadedb.run_query", lambda q, p: rows)
        assert sec_deals._holding_windows() == {"sec:1": ("2025-11-14", "2026-11-04")}
