"""Who filed a Schedule 13D/G about an issuer, from EDGAR's full-text index
(findings item 157): one request lists every such filing with each party's
CIK and name — Newmark's lists Cantor Fitzgerald and Howard Lutnick — where
the 13D/G feed names no filer and every filing would have to be opened."""
from unittest.mock import patch

import httpx

from app.scraper import sec_client, table_pass

NEWMARK = "0001690680"


def _hit(day, form, filer_cik, filer_name, accession):
    return {"_source": {"file_date": day, "form": form, "adsh": accession,
                        "ciks": [NEWMARK, filer_cik],
                        "display_names": [f"NEWMARK GROUP, INC.  (NMRK)  (CIK {NEWMARK})", f"{filer_name}  (CIK {filer_cik})"]}}


def _page(hits, total=None):
    return {"hits": {"total": {"value": len(hits) if total is None else total}, "hits": hits}}


def _filers(*pages):
    asked = []

    def get(url, params=None):
        asked.append((url, dict(params or {})))
        return pages[len(asked) - 1]
    with patch.object(sec_client, "_get", side_effect=get):
        return table_pass._statement_filers(NEWMARK), asked


def test_each_filer_with_its_newest_statement_newest_first():
    got, asked = _filers(_page([
        _hit("2026-11-05", "SCHEDULE 13G/A", "0002100121", "VANGUARD PORTFOLIO MANAGEMENT LLC", "0002100121-26-000900"),
        _hit("2025-10-06", "SCHEDULE 13D/A", "0001024896", "CANTOR FITZGERALD, L. P.", "0001024896-25-000010"),
        _hit("2024-02-01", "SC 13D/A", "0001024896", "CANTOR FITZGERALD, L. P.", "0001024896-24-000003"),
        _hit("2025-10-06", "SCHEDULE 13D/A", "0001250975", "LUTNICK HOWARD W", "0001250975-25-000004"),
    ]))
    assert [(f["name"], f["file_date"], f["form_type"]) for f in got] == [
        ("VANGUARD PORTFOLIO MANAGEMENT LLC", "2026-11-05", "SCHEDULE 13G/A"),
        ("CANTOR FITZGERALD, L. P.", "2025-10-06", "SCHEDULE 13D/A"),      # its newest, not the 2024 one
        ("LUTNICK HOWARD W", "2025-10-06", "SCHEDULE 13D/A")]
    cantor = got[1]
    assert (cantor["cik"], cantor["accession"]) == ("0001024896", "0001024896-25-000010")
    assert cantor["index_url"] == sec_client._filing_index_url(NEWMARK, "0001024896-25-000010")
    # one request, by the issuer's CIK, for both namings of the schedule
    [(url, params)] = asked
    assert url == sec_client.SEARCH_URL and params["ciks"] == NEWMARK and params["from"] == 0
    # the base forms only: the index answers a form with its amendments, and
    # one that is asked for "X/A" beside "X" returns the amendments alone — no
    # original 13G (findings item 164, Slate Path Capital on Wolfspeed)
    assert sorted(params["forms"].split(",")) == ["SC 13D", "SC 13G", "SCHEDULE 13D", "SCHEDULE 13G"]


def test_a_filers_older_statements_follow_its_newest_each_once():
    """The index has a hit for each document of a filing. Findings item 492: where the newest reports nothing any
    more, the statement the graph has is read beside it, and the index says which it was."""
    got, _ = _filers(_page([
        _hit("2024-02-01", "SC 13G/A", "0000102909", "VANGUARD GROUP INC", "a-2"),
        _hit("2026-03-26", "SCHEDULE 13G/A", "0000102909", "VANGUARD GROUP INC", "a-3"),
        _hit("2026-03-26", "SCHEDULE 13G/A", "0000102909", "VANGUARD GROUP INC", "a-3"),      # its exhibit
        _hit("2023-02-09", "SC 13G", "0000102909", "VANGUARD GROUP INC", "a-1"),
        _hit("2024-02-01", "SC 13G/A", "0000102909", "VANGUARD GROUP INC", "a-2"),
        _hit("2025-10-06", "SCHEDULE 13D", "0001024896", "CANTOR FITZGERALD, L. P.", "b-1"),
    ]))
    assert [(f["accession"], [b["accession"] for b in f["before"]]) for f in got] == [("a-3", ["a-2", "a-1"]), ("b-1", [])]
    assert got[0]["before"][0] == {"cik": "0000102909", "name": "VANGUARD GROUP INC", "file_date": "2024-02-01",
                                   "form_type": "SC 13G/A", "accession": "a-2",
                                   "index_url": sec_client._filing_index_url(NEWMARK, "a-2")}


def test_a_filers_last_word_is_its_newest_day_however_its_number_is_written():
    """A filer stands in the graph as a holder, as the party of a group, or as both; who has neither number nor day
    says nothing about a filer."""
    assert table_pass._last_word([("0000102909", "2025-02-01"), ("102909", "2026-03-26T00:00:00"), (102909, None),
                                  (None, "2026-12-01"), ("", "2026-12-02"), ("7", None)]) == {
        "0000102909": "2026-03-26", "0000000007": ""}


def test_the_issuer_itself_is_no_filer_of_its_statements():
    got, _ = _filers(_page([_hit("2025-10-06", "SCHEDULE 13D/A", "0001024896", "CANTOR FITZGERALD, L. P.", "a-1")]))
    assert [f["cik"] for f in got] == ["0001024896"]


def test_a_long_list_is_read_page_by_page_up_to_its_cap():
    first = [_hit(f"2026-01-{d:02d}", "SCHEDULE 13G", f"{d:010d}", f"Filer {d}", f"a-{d}") for d in range(1, 29)]
    second = [_hit("2025-06-01", "SC 13G", "0000000099", "Late Filer", "b-1")]
    got, asked = _filers(_page(first, total=29), _page(second, total=29))
    assert len(got) == 29 and [p["from"] for _, p in asked] == [0, 28]
    with patch.object(table_pass, "STATEMENT_INDEX_MAX", 28):
        got, asked = _filers(_page(first, total=500))
    assert len(asked) == 1 and len(got) == 28


MINE, THEIRS = "005-90000", "005-11111"


def _numbered(day, parties, number, accession, form="SCHEDULE 13G"):
    """A hit as the index gives it: the parties in its order, one file number."""
    return {"_source": {"file_date": day, "form": form, "adsh": accession, "file_num": [number],
                        "ciks": [c for c, _ in parties],
                        "display_names": [f"{n}  (CIK {c})" for c, n in parties]}}


ME, VANGUARD, WOLFSPEED = (NEWMARK, "NEWMARK GROUP, INC."), ("0000102909", "VANGUARD GROUP INC"), ("0000895419", "WOLFSPEED, INC.")


def test_the_issuers_own_statement_names_no_filer_of_the_issuer():
    # findings item 166: State Street's index is its own 13Gs — Wolfspeed is their
    # subject, not a holder of State Street
    got, _ = _filers(_page([
        _numbered("2026-11-10", [WOLFSPEED, ME], THEIRS, "o-1"),
        _numbered("2026-02-01", [ME, VANGUARD], MINE, "a-1")]))
    assert [f["name"] for f in got] == ["VANGUARD GROUP INC"]


def test_the_file_number_decides_where_the_index_lists_the_filer_first():
    # Verisign's index lists Macquarie Bank before it on two 13G/As about Verisign
    macquarie = ("0000900000", "MACQUARIE BANK LTD")
    got, _ = _filers(_page([
        _numbered("2026-02-01", [ME, VANGUARD], MINE, "a-1"),
        _numbered("2025-02-01", [ME, VANGUARD], MINE, "a-2"),
        _numbered("2013-02-14", [macquarie, ME], MINE, "a-3", form="SC 13G/A")]))
    assert sorted(f["name"] for f in got) == ["MACQUARIE BANK LTD", "VANGUARD GROUP INC"]


def test_an_own_statement_listed_issuer_first_is_still_its_own():
    # the order is wrong the other way too: one of three hits of Wolfspeed's number opens with the issuer
    got, _ = _filers(_page([
        _numbered("2026-11-10", [ME, WOLFSPEED], THEIRS, "o-1"),
        _numbered("2026-08-10", [WOLFSPEED, ME], THEIRS, "o-2"),
        _numbered("2026-05-10", [WOLFSPEED, ME], THEIRS, "o-3"),
        _numbered("2026-02-01", [ME, VANGUARD], MINE, "a-1")]))
    assert [f["name"] for f in got] == ["VANGUARD GROUP INC"]


def test_the_cap_counts_the_statements_about_the_issuer_not_its_own():
    own = [_numbered("2026-11-10", [(f"{d:010d}", f"Held {d}"), ME], f"005-0{d}", f"o-{d}") for d in range(1, 4)]
    about = [_numbered("2026-01-05", [ME, ("0000000050", "Filer 50")], MINE, "a-50")]
    with patch.object(table_pass, "STATEMENT_INDEX_MAX", 1), patch.object(table_pass, "STATEMENT_INDEX_SCAN", 100):
        # two pages of its own statements do not use the cap up; the third has one about it
        got, asked = _filers(_page(own, total=10), _page(own, total=10), _page(about + own, total=10))
    assert [f["name"] for f in got] == ["Filer 50"] and [p["from"] for _, p in asked] == [0, 3, 6]


def test_the_scan_ends_and_says_what_it_did_not_reach(caplog):
    own = [_numbered("2026-11-10", [(f"{d:010d}", f"Held {d}"), ME], f"005-0{d}", f"o-{d}") for d in range(1, 4)]
    with patch.object(table_pass, "STATEMENT_INDEX_SCAN", 6), caplog.at_level("WARNING"):
        got, asked = _filers(_page(own, total=5000), _page(own, total=5000))
    assert got == [] and len(asked) == 2
    assert "read for 6 of its 5000 filings" in caplog.text and "0 are about the issuer" in caplog.text


def test_a_list_read_to_its_end_warns_of_nothing(caplog):
    with caplog.at_level("WARNING"):
        _filers(_page([_hit("2025-10-06", "SC 13G", "0000000008", "Good", "a-8")]))
    assert "not reached" not in caplog.text


def test_an_issuer_nobody_filed_about_is_an_empty_list():
    got, _ = _filers(_page([]))
    assert got == []


def test_an_index_that_does_not_answer_is_not_nobody_filed():
    with patch.object(sec_client, "_get", side_effect=httpx.ReadTimeout("stalled")):
        assert table_pass._statement_filers(NEWMARK) is None
    error = httpx.HTTPStatusError("500", request=httpx.Request("GET", "u"), response=httpx.Response(500))
    with patch.object(sec_client, "_get", side_effect=error):
        assert table_pass._statement_filers(NEWMARK) is None


def test_an_error_sent_as_an_answer_is_not_nobody_filed():
    # findings item 320: the index's gateway answers 200 with its own error and no hits —
    # read as an empty list, the table pass was told "asked, nobody filed" and did not ask again
    error = {"errorType": "ConnectionError", "errorMessage": "getaddrinfo EBUSY vpc-efts.es.amazonaws.com"}
    with patch.object(sec_client, "_get", return_value=error), patch("time.sleep"):
        assert table_pass._statement_filers(NEWMARK) is None


def test_a_search_that_timed_out_is_not_nobody_filed():
    partial = {"timed_out": True, "_shards": {"total": 50, "successful": 50, "skipped": 0, "failed": 0},
               "hits": {"total": {"value": 0}, "hits": []}}
    with patch.object(sec_client, "_get", return_value=partial), patch("time.sleep"):
        assert table_pass._statement_filers(NEWMARK) is None


def test_a_hit_without_a_date_or_an_accession_is_passed_over():
    bad = {"_source": {"form": "SC 13G", "ciks": [NEWMARK, "0000000007"], "display_names": ["x", "y"]}}
    got, _ = _filers(_page([bad, _hit("2025-10-06", "SC 13G", "0000000008", "Good", "a-8")]))
    assert [f["name"] for f in got] == ["Good"]


class TestRecentExits:
    """Findings item 159: an exit is a holder's last word against a table of
    the year after it, not years later (Anson Funds on Genius Brands)."""

    def test_an_exit_of_the_last_13g_year_counts(self):
        from app.scraper.table_pass import recent_exits
        assert recent_exits([("The Vanguard Group", "2026-03-26")], "2026-04-15") == ["The Vanguard Group"]

    def test_an_exit_after_the_table_counts(self):
        from app.scraper.table_pass import recent_exits
        assert recent_exits([("Medtronic plc", "2026-10-16")], "2026-08-21") == ["Medtronic plc"]

    def test_an_exit_years_before_does_not(self):
        from app.scraper.table_pass import recent_exits
        assert recent_exits([("Anson Funds Management LP", "2021-02-10")], "2026-09-15") == []

    def test_the_edge_of_the_window(self):
        from app.scraper.table_pass import EXIT_WEIGHT_DAYS, recent_exits
        from datetime import date, timedelta
        edge = (date(2026, 4, 15) - timedelta(days=EXIT_WEIGHT_DAYS)).isoformat()
        before = (date(2026, 4, 15) - timedelta(days=EXIT_WEIGHT_DAYS + 1)).isoformat()
        assert recent_exits([("A", edge), ("B", before)], "2026-04-15") == ["A"]

    def test_names_once_and_no_table_date(self):
        from app.scraper.table_pass import recent_exits
        assert recent_exits([("A", "2026-03-01"), ("A", "2026-03-02")], "2026-04-01") == ["A"]
        assert recent_exits([("A", "2026-03-01")], "") == []
