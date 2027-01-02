"""A holder's second schedule, about another class of the company's shares
(`app/scraper/other_schedules.py`, findings item 375), on the edges of a real ArcadeDB:
Liberty Live Holdings, of which John C. Malone reports the Series A and the Series B in a
Schedule 13D each. Only EDGAR is mocked: its index of who filed about the company, the
statements, the company's share counts."""
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from app import other_classes
from app.scraper import company_share, other_schedules, sec_13dg, sec_client, sec_filer
from app.scraper.sec_shares import SharesOutstanding
from tests.scraper.group_history_docs import party, schedule

pytestmark = pytest.mark.integration

LIVE, CIK, MALONE, FUND = "sec:0002078416", "0002078416", "0000937797", "0001067983"
A, B, C = (f"Series {x} Liberty Live Group Common Stock" for x in "ABC")
CLASSES = {"A": 25_573_685.0, "B": 2_530_951.0, "C": 63_900_854.0}
COVER = SharesOutstanding(sum(CLASSES.values()), "2026-10-31", CLASSES, listed=(("A", A), ("C", C)))
LISTED = {"class": C, "shares": 10_587_143, "percent": 16.568, "day": "2026-09-30", "url": "https://www.sec.gov/list"}


def _holder(it_db, oid, cik, title=A, shares=791_925, pct=3.1, form="13D/A", label="Entity", **more):
    it_db.run_command(f"CREATE (:{label} {{id: '{oid}', name: '{oid}', sec_cik: $cik}})", {"cik": cik})
    props = {"source_id": "sec-edgar", "filing_type": form, "stake_percent": pct, "shares": shares, "share_class": title,
             "event_date": "2025-12-29", **more}
    it_db.run_command(f"MATCH (o:{label} {{id: '{oid}'}}), (e:Entity {{id: '{LIVE}'}}) CREATE (o)-[:OWNS {{"
                      + ", ".join(f"{k}: ${k}" for k in props) + "}]->(e)", props)


@pytest.fixture
def graph(it_db, monkeypatch):
    """The company, and EDGAR: `edgar.file(…)` adds a statement, `edgar.asked` counts the calls of its index."""
    it_db.run_command("CREATE (:Source {id: 'sec-edgar', name: 'SEC EDGAR'})")
    it_db.run_command(f"CREATE (:Entity {{id: '{LIVE}', name: 'Liberty Live Holdings, Inc.', type: 'company', sec_cik: '{CIK}', country: 'US'}})")
    docs, filed = {}, {}

    def file(cik, accession, day, title, shares, pct, number=None):
        docs[accession] = schedule(cik, party("A Holder", shares=shares, pct=pct, alone=True), issuer=CIK, issuer_name="Liberty Live Holdings, Inc.",
                                   title=title, number=number, day="/".join([day[5:7], day[8:], day[:4]]))
        filed.setdefault(cik, []).insert(0, {"cik": cik, "file_date": day, "accession": accession, "index_url": f"https://www.sec.gov/{accession}",
                                             "form_type": "SCHEDULE 13D/A" if number else "SCHEDULE 13D"})

    def index(cik, since=""):
        edgar.asked.append((cik, since))
        return edgar.answer if edgar.answer is not filed else dict(filed)

    edgar = SimpleNamespace(file=file, asked=[], answer=filed, filed=filed)
    monkeypatch.setattr(sec_client, "statements_by_filer", index)
    monkeypatch.setattr(sec_client, "_get_text", lambda url: docs[url.split("/")[-2]])
    monkeypatch.setattr(sec_filer, "fetch_former_names", lambda cik: [])
    monkeypatch.setattr(sec_filer, "person_before_estate", lambda cik, name: None)
    monkeypatch.setattr(sec_13dg, "_issuer_counts", lambda cik: lambda day: None)
    monkeypatch.setattr(sec_13dg, "_rights_changes", lambda cik: lambda after, until: None)
    monkeypatch.setattr(sec_13dg, "still_speaks", lambda form, day, final, pct: True)
    return edgar


def _two_schedules(edgar, cik=MALONE):
    edgar.file(cik, f"{cik}a0", "2025-12-15", A, 251_492, 1.0)
    edgar.file(cik, f"{cik}b0", "2025-12-15", B, 2_465_003, 97.4)
    edgar.file(cik, f"{cik}a1", "2025-12-29", A, 791_925, 3.1, number=1)


def _mark(dry_run=False, classes=CLASSES):
    return other_schedules.mark(LIVE, CIK, "Liberty Live Holdings, Inc.", classes, dry_run)


def _said(it_db):
    return {r["o"]: other_classes.decode(r["said"]) for r in it_db.run_command(
        f"MATCH (o)-[r:OWNS]->(:Entity {{id: '{LIVE}'}}) RETURN o.id AS o, r.other_classes AS said")}


def _set(it_db, oid, **props):
    it_db.run_command(f"MATCH (o {{id: '{oid}'}})-[r:OWNS]->() SET " + ", ".join(f"r.{k} = ${k}" for k in props), props)


SERIES_B = {"class": B, "shares": 2_465_003, "percent": 97.4, "day": "2025-12-15",
            "url": sec_client._filing_index_url(CIK, f"{MALONE}b0"), "form": "13D"}


def test_the_other_schedule_is_kept_beside_the_holding(it_db, graph):
    _two_schedules(graph)
    _holder(it_db, "m", MALONE)
    _holder(it_db, "other", "0000000009")                                   # one statement, or none EDGAR's index knows
    assert _mark(dry_run=True) == 1 and _said(it_db) == {"m": [], "other": []}
    assert _mark() == 1 and _said(it_db) == {"m": [SERIES_B], "other": []}
    assert graph.asked == [(CIK, "2024-12-01")] * 2 and _mark() == 0        # one question for all of them, and nothing new to write
    graph.file(MALONE, "b1", "2026-08-03", B, 0, 0, number=1)               # it has sold them
    assert _mark() == 1 and _said(it_db)["m"] == []


def test_the_list_and_the_statement_leave_each_others_rows(it_db, graph):
    _two_schedules(graph)
    _holder(it_db, "m", MALONE, other_classes=other_classes.encode([LISTED]))
    assert _mark() == 1 and _said(it_db)["m"] == [LISTED, SERIES_B]
    graph.filed.clear()
    assert _mark() == 1 and _said(it_db)["m"] == [LISTED]


@pytest.mark.parametrize("now", [{"until": "2026-06-30"}, {"stale": True}, {"filing_type": "DEF 14A"}, {"filing_type": "Form 4"}])
def test_a_holding_no_schedule_speaks_for_keeps_none(it_db, graph, now):
    _two_schedules(graph)
    _holder(it_db, "m", MALONE)
    _holder(it_db, "still", FUND)
    _mark()
    _set(it_db, "m", **now)
    assert _mark() == 1 and _said(it_db)["m"] == []


def test_nobody_is_asked_about_who_says_no_class_or_files_as_a_group(it_db, graph):
    """A group's other schedule has a line of its own (`group_history`)."""
    _two_schedules(graph)
    _holder(it_db, "g", MALONE, label="VotingGroup")
    _holder(it_db, "plain", FUND, title="Common Stock")
    _holder(it_db, "person", None)
    assert _mark() == 0 and graph.asked == []


def test_the_holders_list_may_tell_which_class_its_statement_is_about(it_db, graph):
    _two_schedules(graph)
    own = {"class": A, "own": True}
    _holder(it_db, "m", MALONE, title="Common Stock", other_classes=other_classes.encode([LISTED, own]))
    assert _mark() == 1 and _said(it_db)["m"] == [LISTED, own, SERIES_B]


@pytest.mark.parametrize("lost", ["index", "statement"])
def test_a_request_that_is_lost_takes_nothing_off(it_db, graph, monkeypatch, lost):
    _two_schedules(graph)
    _holder(it_db, "m", MALONE)
    _mark()

    def nothing(url):
        sec_client._request_lost(url, None, httpx.ReadTimeout("slow"), retried=True)
        raise httpx.ReadTimeout("slow")
    if lost == "index":
        graph.answer = None
    else:
        monkeypatch.setattr(sec_client, "_get_text", nothing)
    assert _mark() == 0 and _said(it_db)["m"] == [SERIES_B]


def _pass(then=None, **only):
    """``then``: the company's counts on the day of a statement."""
    with patch("app.scraper.sec_shares.fetch_shares_outstanding_detail", return_value=COVER), \
         patch("app.scraper.sec_shares.SharesOverTime.classes_at", return_value=then):
        return company_share.mark_all(**only)


def _share(it_db, oid):
    [r] = it_db.run_command(f"MATCH (o {{id: '{oid}'}})-[r:OWNS]->() RETURN r.company_percent AS pct, r.company_partial AS partial")
    return r["pct"], r["partial"]


def test_both_are_a_share_of_the_whole_company(it_db, graph):
    """3.1 % of the Series A and 97.4 % of the Series B are 3.5 % of Liberty Live. Nobody says what the holder has of the Series C, which
    is traded: "at least"."""
    _two_schedules(graph)
    _holder(it_db, "m", MALONE)
    _holder(it_db, "berkshire", FUND, shares=4_986_588, pct=19.5, form="13G", other_classes=other_classes.encode([LISTED]))
    res = _pass()
    assert (res["beside"], res["set"], res["failed"]) == (1, 2, 0)
    assert _share(it_db, "m") == (pytest.approx(100 * 3_256_928 / 92_005_490, abs=0.0001), True)
    assert _share(it_db, "berkshire") == (pytest.approx(100 * 15_573_731 / 92_005_490, abs=0.0001), None)
    assert _pass()["kept"] == 2


def test_a_company_with_one_class_by_now_keeps_neither(it_db, graph):
    """Its classes became one, and no open holding names one of them any more."""
    _two_schedules(graph)
    _holder(it_db, "m", MALONE)
    _pass()
    _set(it_db, "m", share_class="Common Stock")
    asked = len(graph.asked)
    res = _pass()
    assert (res["issuers"], res["beside"], res["cleared"]) == (1, 1, 1) and len(graph.asked) == asked
    assert _said(it_db) == {"m": []} and _share(it_db, "m") == (None, None)


def test_shares_the_first_statement_counts_too_are_added_once(it_db, graph):
    """He could turn each share of Series B into one of Series A, and another holder would report them under both."""
    _two_schedules(graph)
    _holder(it_db, "m", MALONE, shares=791_925 + 2_465_003, pct=11.59)
    _pass()
    assert _said(it_db)["m"] == [{**SERIES_B, "counted": True}]
    assert _share(it_db, "m") == (pytest.approx(100 * 3_256_928 / 92_005_490, abs=0.0001), True)
    more = {**CLASSES, "A": 28_100_000.0}                                   # … unless there were as many of Series A alone
    assert _pass(then=SharesOutstanding(sum(more.values()), "2025-10-31", more))["beside"] == 1 and _said(it_db)["m"] == [SERIES_B]

    def lost(*asked):
        sec_client._request_lost("https://www.sec.gov/cover", {}, httpx.ReadTimeout("stalled"), True)
        return True
    with patch.object(other_schedules, "_counted_already", lost):
        assert _pass()["beside"] == 0                                       # nobody could say: it stays as it is


def test_the_page_names_both(it_db, graph):
    from app.routers.search import get_full_profile
    _two_schedules(graph)
    _holder(it_db, "m", MALONE)
    _pass()
    [owner] = get_full_profile(LIVE)["owners"]
    read = owner["relationship"]["views"]["ownership"]
    assert (read["basis"], read["pct"], read["partial"]) == ("company", 3.5399, True)
    assert read["classes"] == [{"name": "Series A", "pct": 3.1, "shares": 791_925},
                               {"name": "Series B", "pct": 97.4, "shares": 2_465_003, "day": "2025-12-15", "url": SERIES_B["url"], "form": "13D"}]
    assert other_classes.PROP not in owner["relationship"]
