"""The schedule a holder has about another class of a company's shares
(`app/scraper/other_schedules.py`, findings item 375): which one counts. What is
written of it is tested against a real database
(tests/integration/test_other_schedules_it.py)."""
from datetime import date
from types import SimpleNamespace

import pytest

from app.scraper import other_schedules, sec_13dg, sec_client, sec_filer, sec_shares
from tests.scraper.group_history_docs import party, schedule

LIVE, MALONE = "0002078416", "0000937797"
A, B, C = (f"Series {x} Liberty Live Group Common Stock, par value $0.01 per share" for x in "ABC")
A_NO, B_NO, C_NO = "530909100", "530909209", "530909308"
CLASSES = {"A": 25_573_685.0, "B": 2_530_951.0, "C": 63_900_854.0}


class _Day(date):
    @classmethod
    def today(cls):
        return cls(2027, 1, 1)


@pytest.fixture
def edgar(monkeypatch):
    """EDGAR with the holder's statements: `edgar(accession, day filed, title, …)` adds one and
    returns it as the index lists it."""
    docs, asked = {}, []

    def text(url):
        asked.append(url.split("/")[-2])
        return docs[asked[-1]]

    def file(accession, filed, title=A, shares=791_925, pct=3.1, number=None, cusip=None, filer=MALONE, form=None, **more):
        who = more.pop("parties", None) or [party("John C. Malone", shares=shares, pct=pct, alone=True)]
        docs[accession] = schedule(filer, *who, issuer=LIVE, issuer_name="Liberty Live Holdings, Inc.", title=title, number=number,
                                   day=more.pop("day", "/".join([filed[5:7], filed[8:], filed[:4]])), cusip=cusip, **more)
        return {"cik": MALONE, "file_date": filed, "accession": accession, "index_url": f"https://www.sec.gov/{accession}",
                "form_type": form or ("SCHEDULE 13D/A" if number else "SCHEDULE 13D")}

    monkeypatch.setattr(sec_client, "_get_text", text)
    monkeypatch.setattr(sec_filer, "fetch_former_names", lambda cik: [])
    monkeypatch.setattr(sec_filer, "person_before_estate", lambda cik, name: None)
    monkeypatch.setattr(sec_13dg, "_issuer_counts", lambda cik: lambda day: None)
    monkeypatch.setattr(sec_13dg, "_rights_changes", lambda cik: lambda after, until: None)
    monkeypatch.setattr(sec_13dg, "date", _Day)
    file.asked = asked
    return file


def _beside(*entries, mine="A", classes=CLASSES, numbers=None, name="Liberty Live Holdings, Inc."):
    newest_first = sorted(entries, key=lambda e: e["file_date"], reverse=True)
    return other_schedules.beside({mine} if mine else set(), newest_first, LIVE, name, numbers or {}, classes)


def test_two_schedules_of_one_holder(edgar):
    """Malone's of 15 December 2025; the one on Series A was amended two weeks later, and a scrape reads that alone."""
    rows = _beside(edgar("b0", "2025-12-15", B, 2_465_003, 97.4, cusip=B_NO), edgar("a0", "2025-12-15", A, 251_492, 1.0, cusip=A_NO),
                   edgar("a1", "2025-12-29", A, 791_925, 3.1, number=1, cusip=A_NO))
    assert rows == [{"class": B, "shares": 2_465_003, "percent": 97.4, "day": "2025-12-15", "url": sec_client._filing_index_url(LIVE, "b0"),
                     "form": "13D"}]


def test_of_each_other_class_and_as_of_the_day_it_speaks_of(edgar):
    b, c = edgar("b0", "2025-12-29", B, 2_465_003, 97.4, day="12/15/2025"), edgar("c0", "2026-01-05", C, 5_000_000, 7.8)
    rows = _beside(edgar("a0", "2025-12-15"), b, c)
    assert [(r["class"], r["day"]) for r in rows] == [(B, "2025-12-15"), (C, "2026-01-05")]


def test_one_that_states_no_count_says_nothing(edgar):
    assert _beside(edgar("a0", "2025-12-15"), edgar("b0", "2025-12-15", B, 0, 97.4)) == []


def test_its_newest_word_counts(edgar):
    entries = [edgar("b0", "2025-12-15", B, 2_465_003, 97.4), edgar("a0", "2025-12-15"), edgar("b1", "2026-06-01", B, 2_000_000, 79.0, number=1),
               edgar("a1", "2026-09-01", number=1)]
    assert [(r["shares"], r["day"], r["form"]) for r in _beside(*entries)] == [(2_000_000, "2026-06-01", "13D/A")]
    assert _beside(*entries, edgar("b2", "2026-08-03", B, 0, 0, number=2)) == []                    # it has left the class


def test_a_last_report_of_it_speaks_for_its_own_day_alone(edgar):
    """A Schedule 13D says in words that it is the last, where its holder has 5 percent or less."""
    last = edgar("b1", "2026-08-03", B, 50_000, 2.0, number=1,
                 note="As of August 3, 2026, the Reporting Person ceased to be the beneficial owner of more than five percent of the shares.")
    assert _beside(edgar("a0", "2025-12-15"), last, edgar("a1", "2026-09-01", number=1)) == []


def test_a_statement_too_old_for_its_form_speaks_for_today_no_more(edgar, monkeypatch):
    entries = [edgar("b0", "2025-12-15", B, 2_465_003, 97.4), edgar("a0", "2025-12-15")]
    assert len(_beside(*entries)) == 1
    monkeypatch.setattr(_Day, "today", classmethod(lambda cls: cls(2030, 12, 31)))                  # a Schedule 13D has five years
    assert _beside(*entries) == []


class TestTheSameSharesUnderAnotherName:
    """Asset Entities merged into Strive in September 2025, and its Class B became Strive's Class A: the next statement
    of a holder amends the one before, and says another letter."""

    def test_an_amendment_that_goes_on_where_the_other_ended(self, edgar):
        entries = [edgar("b0", "2025-08-25", "Class B Common Stock", 1_268_427, 8.1),
                   edgar("a1", "2025-11-14", "Class A Common Stock", 41_446_863, 9.99, number=1),
                   edgar("a2", "2026-02-17", "Class A Common Stock", 46_028_632, 6.3, number=2)]
        assert _beside(*entries) == []
        assert len(_beside(*entries, edgar("a", "2025-08-25", "Class A Common Stock"))) == 1        # no, there were two
        assert len(_beside(entries[0], edgar("a7", "2025-11-14", "Class A Common Stock", number=7))) == 1
        assert len(_beside(entries[0], edgar("a", "2025-11-14", "Class A Common Stock"))) == 1      # a schedule of its own, begun later
        unnumbered = edgar("b9", "2025-08-25", "Class B Common Stock", form="SCHEDULE 13D/A")
        assert len(_beside(unnumbered, edgar("a", "2025-11-14", "Class A Common Stock"))) == 1      # … whatever the other is
        later = edgar("b3", "2025-11-14", "Class B Common Stock", number=3)
        assert len(_beside(edgar("a4", "2025-08-25", "Class A Common Stock", number=4), later)) == 1          # nor does a later one go before

    @pytest.mark.parametrize("no_number", ["a", "b"])
    def test_an_amendment_without_a_number_proves_nothing(self, edgar, no_number):
        a = edgar("a", "2025-11-14", "Class A Common Stock", number=None if no_number == "a" else 7, form="SCHEDULE 13D/A")
        b = edgar("b", "2025-08-25", "Class B Common Stock", number=None if no_number == "b" else 3, form="SCHEDULE 13D/A")
        assert _beside(a, b) == []

    def test_a_number_of_another_issuers(self, edgar):
        """A 13G begun anew, and the old one still inside its time."""
        old, new = "04541A204", "862945300"
        entries = [edgar("b0", "2025-08-25", "Class B Common Stock", 802_693, 5.1, cusip=old),
                   edgar("a0", "2026-11-13", "Class A Common Stock", 5_884_324, 6.6, cusip=new)]
        assert _beside(*entries) == []
        entries[0] = edgar("b0", "2025-08-25", "Class B Common Stock", 802_693, 5.1, cusip="04541A205")      # no number at all: its last digit
        assert len(_beside(*entries)) == 1

    def test_a_class_the_company_has_no_more(self, edgar):
        entries = [edgar("b0", "2025-12-15", B, 2_465_003, 97.4), edgar("a0", "2025-12-15")]
        assert _beside(*entries, classes={"A": 1.0, "C": 1.0}) == []
        assert len(_beside(*entries, classes={})) == 1                                              # its cover counts none


def test_a_class_named_by_its_number_alone(edgar):
    """Vanguard writes "Common Stock" of both of Zillow's."""
    numbers = {A_NO: "A", C_NO: "C"}
    entries = [edgar("a0", "2026-07-30", "Common Stock", cusip=A_NO), edgar("c0", "2026-05-01", "Common Stock", 14_030_078, 7.5, cusip=C_NO)]
    assert [(r["class"], r["shares"]) for r in _beside(*entries, numbers=numbers)] == [("Class C", 14_030_078)]
    assert _beside(*entries) == [] and _beside(*entries, mine=None) == []                           # nobody knows the numbers, or which one is the holding's
    named = [edgar("a1", "2026-07-30"), entries[1]]
    assert _beside(*named, classes={}) == []                                                        # … or what the other one is about


def test_none_of_them_is_about_the_class_of_the_holding(edgar):
    """Its own one is typed, or under another's number: nothing to hold them against."""
    assert _beside(edgar("b0", "2025-12-15", B), edgar("b1", "2026-06-01", B, number=1)) == []


def test_anothers_statement_that_names_the_holder(edgar):
    """EDGAR's index lists a joint statement under each of its parties."""
    joint = edgar("b0", "2025-12-15", B, filer="0000000123",
                  parties=[party("Doe Family Trust", "0000000123", shares=5, pct=9.9), party("John C. Malone", MALONE, shares=5, pct=9.9)])
    assert _beside(edgar("a0", "2025-12-15"), joint) == []


def test_a_joint_one_of_its_own(edgar):
    """What its parties share is the filer's as the row of each says it."""
    joint = edgar("b0", "2025-12-15", B, parties=[party("John C. Malone", MALONE, shares=2_000, pct=9.9), party("Jane Doe", shares=2_000, pct=9.9)])
    assert [(r["shares"], r["percent"]) for r in _beside(edgar("a0", "2025-12-15"), joint)] == [(2_000, 9.9)]


def test_the_count_is_of_what_its_percentage_is(edgar, monkeypatch):
    """A pact's percentage is of all its parties vote, and so is the count beside it, not of the filer's own shares."""
    said = {"stake_percent": None, "bloc_percent": 9.9, "shares": 500, "voting_shares": 2_000, "until": None, "final_report": None,
            "form_type": "SCHEDULE 13D", "filing_type": "13D", "file_date": "2026-12-15", "event_date": None, "share_class": B, "source_url": "u"}
    monkeypatch.setattr(sec_13dg, "fetch_ownership_filings", lambda *a, **kw: [said])
    assert [(r["shares"], r["percent"], r["day"]) for r in _beside(edgar("a0", "2025-12-15"), edgar("b0", "2026-12-15", B))] == [(2_000, 9.9, "2026-12-15")]


def test_shares_beside_shares_and_preferred_beside_preferred(edgar):
    """Morgan Stanley has two series of a fund's preferred stock; a holder's preferred stock is no class of its shares."""
    a, b = "4.375% Series A Cumulative Preferred Stock", "4.75% Series B Cumulative Preferred Shares"
    preferred = edgar("p0", "2026-10-05", a, 106_583, 7.4)
    fund = {"name": "An Example Fund, Inc.", "classes": {}}
    assert [r["class"] for r in _beside(preferred, edgar("p1", "2026-10-05", b, 212_407, 8.9), mine="B", **fund)] == [a]
    assert _beside(preferred, edgar("c0", "2026-10-05", "Class B Common Stock"), mine="B", **fund) == []


@pytest.mark.parametrize("holding, counted", [
    ({"shares": 791_925.0, "stake_percent": 3.0812, "filed_stake_percent": 3.1}, False),            # Malone's: "does not include" the other
    ({"shares": 3_256_928.0, "stake_percent": 11.59}, True),                                        # both, of both classes
    ({"shares": 3_256_928.0, "stake_percent": 9.0, "filed_stake_percent": 11.59}, True),            # … divided again since
    ({"shares": 3_256_928.0, "stake_percent": 12.74}, False),                                       # as many of Series A alone
    ({"shares": 791_925.0, "stake_percent": 1.0}, False),                                           # fewer than the other has: a percentage of something else
    ({"shares": None, "stake_percent": 11.59}, False), ({"shares": 3_256_928.0, "stake_percent": None}, False)])
def test_shares_the_holdings_own_count_has_already(holding, counted):
    """Who can turn Series B into Series A may report them under both, and its percentage is of both then."""
    row = {"class": B, "shares": 2_465_003}
    assert other_schedules._counted_already(holding, row, {"A"}, CLASSES, None) is counted
    assert other_schedules._counted_already(holding, row, {"A"}, {}, None) is False                 # the cover tells no class


@pytest.mark.parametrize("then, counted", [
    ({"A": 176_722_235.0, "B": 12_968_658.0, "C": 151_396_673.0}, False),                           # BlackRock's: bought back since
    ({"A": 168_900_000.0}, True), ({"B": 12_968_658.0}, True), (None, True)])                       # by today's where that day's is not known
def test_by_the_shares_its_class_had_on_the_day(then, counted):
    today, asked = {"A": 170_729_231.0, "B": 12_968_658.0, "C": 148_693_808.0}, []

    def classes_at(day):
        asked.append(day)
        return then and sec_shares.SharesOutstanding(sum(then.values()), "2026-07-17", then)
    holding = {"shares": 8_873_117.0, "stake_percent": 5.1972, "filed_stake_percent": 5.02, "event_date": "2026-09-30", "source_date": "2026-10-27"}
    counts = SimpleNamespace(classes_at=classes_at)
    for h in (holding, {**holding, "event_date": None}):
        assert other_schedules._counted_already(h, {"class": "Class C Stock", "shares": 7_670_858}, {"A"}, today, counts) is counted
    assert asked == ["2026-09-30", "2026-10-27"]
    assert other_schedules._counted_already({**holding, "event_date": None, "source_date": None}, {"shares": 7_670_858}, {"A"}, today, counts) is True
    assert len(asked) == 2


def test_what_is_not_asked(edgar):
    typed = {**edgar("t0", "2023-02-14", B), "form_type": "SC 13D"}
    assert _beside(typed, edgar("a0", "2025-12-15")) == [] and edgar.asked == ["a0"]                 # a typed cover
    edgar.asked.clear()
    assert _beside(edgar("a0", "2025-12-15")) == [] and edgar.asked == []                            # one statement has no other beside it
    assert _beside(edgar("b0", "2025-12-15", B), edgar("a0", "2025-12-15"), mine=None) == [] and edgar.asked == []      # nor one nobody can place
