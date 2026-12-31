"""The 13D/G holder list reads EDGAR's browse feed past its first page (findings
item 49), and by the company's file number where its own filings fill the pages
(findings item 485).

The feed lists the SC filings where a company is the subject OR the filer, 100 a
page. Bank of America's first page was 98 of its own filings to 2 about it, and
reached back only nine months; three outbound filings on 2026-11-03 pushed
Vanguard Group's 13G/A of 2026-01-30 to position 101, and the closed holding it
carried vanished between two rebuilds. Of BlackRock's newest thousand none was
about BlackRock. These tests drive `fetch_ownership_filings` over a paged feed:
real Vanguard filings (GCI Liberty, 10.84 % then 0) behind the issuer's own.
"""
from unittest.mock import patch

import httpx
import pytest

from app.scraper import sec_13dg, sec_13dg_text, sec_client, sec_filer

ISSUER = "0002057463"           # GCI Liberty, the subject of the two real Vanguard filings
ZERO_XML = ("https://www.sec.gov/Archives/edgar/data/2057463/"
            "000010290926000394/primary_doc.xml")
HELD_XML = ("https://www.sec.gov/Archives/edgar/data/2057463/"
            "000010290926000024/primary_doc.xml")


NUMBER, FORMER = "005-94709", "005-41053"       # the issuer's SEC file number, and one it bore before
EXIT, HELD = ("0000102909-26-000394", "2026-03-26"), ("0000102909-26-000024", "2026-01-07")


def _fixture(name: str) -> str:
    import os
    return open(os.path.join(os.path.dirname(__file__), "fixtures", name)).read()


def _entry(acc: str, date: str, form: str = "SCHEDULE 13G/A", number: str = NUMBER) -> str:
    """One entry; the file number is the subject's: one the company filed about another carries none."""
    return (f'<entry><category term="{form}"/><content type="text/xml">'
            f'<filing-href>https://x.test/{acc}.htm</filing-href>'
            f'<filing-date>{date}</filing-date>'
            f'<accession-number>{acc}</accession-number>'
            f'{f"<file-number>{number}</file-number>" if number else ""}'
            f'</content></entry>')


def _page(entries: list[str]) -> str:
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{"".join(entries)}</feed>'


def _outbound(n: int, start: int = 0, account: str = ISSUER) -> list[str]:
    """The issuer's own statements about others — what crowds a bank's page —,
    sent in through its own account or an agent's."""
    return [_entry(f"{account}-26-{start + i:06d}", "2026-10-01", number="") for i in range(n)]


def _offers(n: int) -> list[str]:
    """Filings about the issuer that are no 13D/G: they fill a page and are never opened."""
    return [_entry(f"0001193125-26-{i:06d}", "2026-10-01", "SC TO-T/A") for i in range(n)]


class _Feed:
    """A fake `_get_text`: the list by CIK and the lists by file number, page by
    page; documents by URL, 404 otherwise. ``fail_at`` names a list's page that
    is lost to the network."""

    def __init__(self, pages: list[str], docs: dict | None = None, fail_at: int | None = None,
                 by_number: dict[str, list[str]] | None = None, fail_number_at: int | None = None):
        self.pages, self.docs, self.by_number = pages, docs or {}, by_number or {}
        self.fail_at, self.fail_number_at = fail_at, fail_number_at
        self.starts: list[int] = []                 # of the list by CIK
        self.numbers: list[tuple[str, int]] = []    # (file number, start) of the lists by number

    def __call__(self, url, params=None):
        if params is not None:                       # the browse call
            start, number = int(params.get("start", 0)), params.get("filenum")
            assert params["count"] == str(sec_13dg.OWNERSHIP_FEED_PAGE) and ("CIK" in params) is (number is None)
            assert (params["owner"], params["type"]) == ("include", "SC")
            self.numbers.append((number, start)) if number else self.starts.append(start)
            index = start // sec_13dg.OWNERSHIP_FEED_PAGE
            if index == (self.fail_number_at if number else self.fail_at):
                raise httpx.ReadTimeout("stalled")
            pages = self.by_number.get(number, []) if number else self.pages
            return pages[index] if index < len(pages) else _page([])
        if url not in self.docs:
            raise httpx.HTTPStatusError("404", request=httpx.Request("GET", url),
                                        response=httpx.Response(404))
        return self.docs[url]


def _record(*numbers: str, older: bool = True) -> dict:
    """The issuer's own record: a statement about it under each number, one of its own, an annual report;
    with older pages beside it, or all there is."""
    forms = [("SCHEDULE 13G", n) for n in numbers] + [("SCHEDULE 13G", ""), ("10-K", "001-99999")]
    return {"filings": {"recent": {"form": [f for f, _ in forms], "filingDate": ["2026-03-26"] * len(forms),
                                   "accessionNumber": ["x"] * len(forms), "fileNumber": [n for _, n in forms]},
                        "files": [{"name": "CIK-submissions-001.json"}] if older else []}}


def _run(feed: _Feed, record=None, **kw):
    with patch.object(sec_client, "_get_text", side_effect=feed), \
         patch.object(sec_client, "_submissions", side_effect=record if callable(record) else None,
                      return_value=record or _record()) as feed.record, \
         patch.object(sec_filer, "fetch_former_names", return_value=[]):
        return sec_13dg.fetch_ownership_filings("GCI Liberty Inc", ISSUER, **kw)


def _entries(feed: _Feed, record=None) -> list[str]:
    """The accession numbers the list gives, all of it asked for."""
    with patch.object(sec_client, "_get_text", side_effect=feed), \
         patch.object(sec_client, "_submissions", return_value=record or _record()) as feed.record:
        return [e["accession"] for e in sec_13dg._ownership_feed_entries(ISSUER)]


VANGUARD_DOCS = {ZERO_XML: _fixture("13ga_vanguard_exit.xml"),
                 HELD_XML: _fixture("13ga_vanguard_held.xml")}


def test_a_holding_behind_a_full_page_of_the_issuers_own_filings_is_read():
    """Bank of America's case: the exit sits on page one behind the issuer's own,
    the holding it closes comes with the list by the issuer's number."""
    feed = _Feed([_page(_outbound(99) + [_entry(*EXIT)])], VANGUARD_DOCS,
                 by_number={NUMBER: [_page([_entry(*EXIT), _entry(*HELD)])]})
    res = _run(feed)
    assert (feed.starts, feed.numbers) == ([0], [(NUMBER, 0)])
    assert len(res) == 1
    assert res[0]["stake_percent"] == 10.84
    assert res[0]["until"] == "2026-03-13"          # closed by the exit on page one


def test_a_company_whose_pages_hold_only_its_own_filings_is_read_by_its_number():
    """BlackRock's case (findings item 485): its record says the number, no page does."""
    feed = _Feed([_page(_outbound(100, start=i * 100)) for i in range(30)], VANGUARD_DOCS,
                 by_number={NUMBER: [_page([_entry(*HELD)])]})
    res = _run(feed, _record(NUMBER))
    assert [r["stake_percent"] for r in res] == [10.84]
    assert (feed.starts, feed.numbers) == ([0], [(NUMBER, 0)])


@pytest.mark.parametrize("record", [_record(), lambda cik: (_ for _ in ()).throw(httpx.ReadTimeout("stalled"))])
def test_without_a_number_the_pages_go_on_until_one_shows_it(record):
    """Nothing about the company in its record (or the record lost): the first
    entry about it, two pages on, says the number."""
    feed = _Feed([_page(_outbound(100)), _page(_outbound(100, start=100)), _page(_outbound(99, start=200) + [_entry(*EXIT)]),
                  _page(_outbound(100, start=300))], VANGUARD_DOCS, by_number={NUMBER: [_page([_entry(*EXIT), _entry(*HELD)])]})
    res = _run(feed, record)
    assert [r["stake_percent"] for r in res] == [10.84]
    assert (feed.starts, feed.numbers, feed.record.call_count) == ([0, 100, 200], [(NUMBER, 0)], 1)


def test_a_fund_house_nobody_ever_reported_on_is_not_searched_to_the_cap():
    """Lone Pine Capital's record holds everything it has filed, and nothing about it."""
    feed = _Feed([_page(_outbound(100, start=i * 100)) for i in range(30)])
    assert _entries(feed, _record(older=False)) == []
    assert (feed.starts, feed.numbers) == ([0], [])
    feed = _Feed([_page(_outbound(99) + [_entry(*EXIT)])], by_number={NUMBER: [_page([_entry(*EXIT), _entry(*HELD)])]})
    assert _entries(feed, _record(older=False)) == [EXIT[0], HELD[0]], "the page itself shows a number"


def test_a_list_that_is_mostly_about_the_company_is_read_by_cik_to_its_end():
    """The older of two numbers a company has borne may stand there alone."""
    old = _entry("0000315066-04-000111", "2004-02-14", "SC 13G", FORMER)
    feed = _Feed([_page(_outbound(50) + _offers(49) + [_entry(*EXIT)]), _page([_entry(*HELD), old])],
                 by_number={NUMBER: [_page([_entry(*EXIT), _entry(*HELD)])]})
    assert _entries(feed) == [EXIT[0], HELD[0], "0000315066-04-000111"]
    assert (feed.starts, feed.numbers, feed.record.call_count) == ([0, 100], [], 0)


def test_the_lists_of_two_numbers_come_as_one_newest_first():
    """The number its record knows beside the one the page shows; what page one gave is not given again."""
    between, old = ("0000315066-26-000200", "2026-02-10"), ("0000315066-04-000111", "2004-02-14")
    feed = _Feed([_page(_outbound(99) + [_entry(*EXIT)])],
                 by_number={NUMBER: [_page([_entry(*EXIT), _entry(*HELD)])],
                            FORMER: [_page([_entry(*between, number=FORMER), _entry(*old, number=FORMER)])]})
    assert _entries(feed, _record(NUMBER, FORMER)) == [EXIT[0], between[0], HELD[0], old[0]]


def test_the_list_by_number_is_read_page_by_page():
    feed = _Feed([_page(_outbound(100))],
                 by_number={NUMBER: [_page([_entry(*EXIT)] + _offers(99)), _page([_entry(*HELD)] + _offers(9))]})
    assert _entries(feed, _record(NUMBER)) == [EXIT[0], HELD[0]]
    assert feed.numbers == [(NUMBER, 0), (NUMBER, 100)]


def test_a_short_page_is_the_last_one():
    feed = _Feed([_page(_outbound(3) + [_entry(*HELD)])], VANGUARD_DOCS)
    _run(feed)
    assert (feed.starts, feed.numbers) == ([0], [])


def test_no_further_page_once_enough_holders_are_found():
    feed = _Feed([
        _page([_entry(*HELD)] + _outbound(99)),
        _page(_outbound(100, start=100)),
    ], VANGUARD_DOCS)
    res = _run(feed, limit=1)
    assert len(res) == 1
    assert (feed.starts, feed.numbers, feed.record.call_count) == ([0], [], 0)


def test_paging_stops_at_the_page_cap():
    feed = _Feed([_page(_outbound(100, start=i * 100)) for i in range(30)])
    assert _run(feed) == []
    assert len(feed.starts) == sec_13dg.OWNERSHIP_FEED_MAX_PAGES and feed.record.call_count == 1
    feed = _Feed([_page(_outbound(100))], by_number={NUMBER: [_page(_offers(100))] * 30})
    assert _entries(feed, _record(NUMBER)) == []
    assert len(feed.numbers) == sec_13dg.OWNERSHIP_FEED_MAX_PAGES


def test_the_filings_opened_stay_within_the_old_budget():
    """Paging must not turn one page's 100 openings into a thousand."""
    pages = [_page([_entry(f"0000950170-26-{i * 100 + j:06d}", "2026-05-01")
                    for j in range(100)]) for i in range(5)]
    feed = _Feed(pages)
    with patch.object(sec_13dg_text, "_fetch_filing_index", return_value=(None, None, None)) as index:
        _run(feed)
    assert index.call_count == sec_13dg.OWNERSHIP_MAX_OPENED
    assert len(feed.starts) <= 2


def test_the_issuers_own_filings_are_not_opened_whoever_sent_them_in():
    """Berkshire's SC 13s about others go in through filing agents, so their
    accession numbers look like anybody's; until findings item 485 they were
    opened, and used up the budget the statements about it were to be read with."""
    feed = _Feed([_page(_outbound(60, account="0000950170") + [_entry(*HELD)])], VANGUARD_DOCS)
    with patch.object(sec_13dg_text, "_fetch_filing_index", side_effect=AssertionError("opened")):
        assert [r["stake_percent"] for r in _run(feed)] == [10.84]


@pytest.mark.parametrize("feed", [
    _Feed([_page([_entry(*HELD)] + _offers(99)), _page([])], VANGUARD_DOCS, fail_at=1),
    _Feed([_page([_entry(*HELD)] + _outbound(99))], VANGUARD_DOCS, by_number={NUMBER: [_page([])]}, fail_number_at=0),
], ids=["by CIK", "by number"])
def test_a_failed_later_page_keeps_what_was_read_and_marks_the_list_partial(feed):
    token = sec_client._failed_sections.set([])
    try:
        res = _run(feed)
        failed = sec_client._failed_sections.get()
    finally:
        sec_client._failed_sections.reset(token)
    assert [r["stake_percent"] for r in res] == [10.84]
    assert failed == [sec_client.SECTION_OWNERS]


def test_a_failed_first_page_loses_the_section():
    feed = _Feed([_page([])], fail_at=0)
    token = sec_client._failed_sections.set([])
    try:
        assert _run(feed) == []
        assert sec_client._failed_sections.get() == [sec_client.SECTION_OWNERS]
    finally:
        sec_client._failed_sections.reset(token)


@pytest.mark.parametrize("entry", [
    "<entry/>", '<entry><category/><content type="text/xml"/></entry>',
    f'<entry><category term="SC 13G"/><content type="text/xml"><file-number>{NUMBER}</file-number></content></entry>'])
def test_an_entry_without_a_filing_is_passed_over(entry):
    assert _entries(_Feed([_page([entry, _entry(*HELD)])])) == [HELD[0]]


def test_a_page_that_is_no_feed_ends_the_list():
    assert _entries(_Feed(["<html>maintenance"])) == []
