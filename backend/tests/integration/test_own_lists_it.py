"""The holders' own quarterly lists beside the statements that have run out
(`app/scraper/own_lists.py`): the finishing step, the writers after it, and what
the pages read — against a real ArcadeDB, with a small EDGAR of lists."""
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from app import other_classes
from app.scraper import own_lists, sec_shares
from app.scraper.sec_shares import SharesOutstanding
from tests.scraper.edgar_13f import Edgar13F
from tests.scraper.test_own_lists import ACME, CL_A, CL_C, CLASSES, DEC, JUN, MAR, ME, SEP, SOLAR, TITLES, _usd, a_list, others

pytestmark = pytest.mark.integration

DAY = "2026-12-31"
URL = "https://www.sec.gov/Archives/edgar/data/900/000000030126000009/0000000301-26-000009-index.htm"
BLOCK = ("day", "shares", "percent", "class", "partial", "why")


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    from app.scraper import sec_writer
    monkeypatch.setattr(own_lists, "_today", lambda: DAY)
    monkeypatch.setattr(sec_writer, "today", lambda: DAY)


@pytest.fixture
def graph(it_db):
    it_db.run_command("CREATE (:Source {id: 'sec-edgar', name: 'SEC EDGAR'})")
    for cid, name, cusip in (("acme", "Acme Corp", ACME[2]), ("solar", "First Solar, Inc.", SOLAR[2])):
        it_db.run_command("CREATE (:Entity {id: $i, name: $n, type: 'company', sec_cik: $c, cusip: $u})",
                          {"i": cid, "n": name, "c": "0000000500", "u": cusip})
    for oid, cik in (("m", "0000000301"), ("sub", "0000000077"), ("other", "0000000302")):
        it_db.run_command("CREATE (:Entity {id: $i, name: $n, type: 'company', sec_cik: $c})", {"i": oid, "n": f"Manager {oid}", "c": cik})
    return it_db


def _report(owner="m", company="acme", **kw):
    """A manager's last report, 5 % of the company's 20,000 shares on 31 December 2025, as the scrape writes it."""
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(**{"owner_id": owner, "owned_id": company, "source_id": "sec-edgar", "ownership_type": "minority", "file_date": "2026-02-10",
                        "filing_type": "13G/A", "source_url": URL, "stake_percent": 5.0, "shares": 1000, "event_date": DEC,
                        "share_class": "Common Stock", "final_report": DEC, **kw})


def _edges(db, company="acme"):
    return {r["owner"]: r for r in db.run_command(
        "MATCH (a)-[r:OWNS]->(:Entity {id: $c}) RETURN a.id AS owner, r.stake_percent AS pct, r.filing_type AS form, r.stale AS stale, "
        "r.stale_reason AS reason, r.stale_since AS since, r.stale_source_url AS stale_url, r.until AS until, r.until_reason AS end_reason, "
        "r.until_source_url AS end_url, r.own_list_url AS url, " + ", ".join(f"r.own_list_{f} AS {f}" for f in BLOCK), {"c": company})}


def _block(edge):
    return tuple(edge[f] for f in BLOCK)


@contextmanager
def _edgar(*filings, total=20_000, then=None, **kw):
    """``total``: the company's newest share count; ``then``: that of any earlier day, the same by default."""
    edgar = Edgar13F([*filings], **kw)
    count = (lambda cik, *a: SharesOutstanding(total, "2026-10-31", {})) if isinstance(total, int) else total
    with edgar.serve(), patch.object(sec_shares, "fetch_shares_outstanding_detail", side_effect=count), \
            patch.object(sec_shares.SharesOverTime, "at", lambda self, day: SharesOutstanding(then, day, {}) if then else count(self.cik)):
        yield edgar


def _mark(*filings, dry_run=False, holder=None, **kw):
    with _edgar(*filings, **kw):
        return own_lists.mark_all(dry_run=dry_run, holder=holder)


THERE = a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400))
GONE = a_list(DEC, (*ACME, 1000)), a_list(JUN, SOLAR), *others(JUN)


def _counts(res):
    return {k: v for k, v in res.items() if k in ("set", "kept", "ended", "cleared", "failed", "there") and v}, dict(res["left"])


class TestTheStep:
    def test_what_the_newest_list_says_stands_beside_the_report(self, graph):
        _report()
        res = _mark(*THERE)
        e = _edges(graph)["m"]
        assert _block(e) == (SEP, 400, 2.0, "COM", None, "final_report") and e["url"].endswith("0000000301-26-000001-index.htm")
        assert (e["pct"], e["form"], e["until"]) == (5.0, "13G/A", None)                # the report is as it was
        assert (e["stale"], e["reason"], e["since"], e["stale_url"]) == (False, None, None, None)
        assert _counts(res) == ({"set": 1}, {}) and (res["holders"], res["asked"]) == (1, 1)
        assert _counts(_mark(*THERE)) == ({"kept": 1}, {})

    def test_what_the_lists_name_no_longer_has_ended(self, graph):
        _report()
        res = _mark(*GONE)
        e = _edges(graph)["m"]
        assert (e["until"], e["end_reason"], e["stale"], e["reason"]) == (JUN, "not_in_own_list", False, None)
        assert e["end_url"].endswith("0000000301-26-000001-index.htm") and _block(e) == (None,) * 6
        assert _counts(res) == ({"ended": 1}, {}) and res["lines"] == [f"Manager m → Acme Corp: ended by {JUN}, the first list without it"]
        assert _mark(*GONE)["asked"] == 0

    def test_a_dry_run_says_the_same_and_writes_nothing(self, graph):
        _report()
        before = _edges(graph)
        assert _counts(_mark(*THERE, dry_run=True)) == ({"set": 1}, {}) and _counts(_mark(*GONE, dry_run=True)) == ({"ended": 1}, {})
        assert _edges(graph) == before

    def test_who_is_asked(self, graph):
        """Holdings by a statement, whether it has run out or not, of a holder with a number; not those ended, dimmed for
        another reason, of another security, a filing group's, or from another kind of record."""
        graph.run_command("CREATE (:Person {id: 'p', full_name: 'Jane Roe', sec_cik: '0000000305'})")
        graph.run_command("CREATE (:VotingGroup {id: 'g', sec_cik: '0000000306'})")
        graph.run_command("CREATE (:Entity {id: 'nobody', name: 'No Number', type: 'company'})")
        owns = {"13G": "filing_type: '13G/A', stale: true, stale_reason: 'not_restated'",
                "table": "filing_type: 'DEF 14A', stale: true, stale_reason: 'table_outdated'",
                "in force": "filing_type: '13G/A', stale: false, shares: 1000", "its table": "filing_type: '10-K/A', stake_percent: 5.0",
                "votes alone": "filing_type: 'DEF 14A', voting_power_pct: 5.0", "Form 4": "filing_type: 'Form 4', shares: 1000",
                "13F": "filing_type: '13F', stale: true, stale_reason: '13f_not_confirmed'",
                "ended": "filing_type: '13G/A', stale: true, stale_reason: 'not_restated', until: '2026-05-01'",
                "preferred": "filing_type: '13G/A', stale: true, stale_reason: 'not_restated', security_kind: 'preferred'",
                "gleif": "filing_type: '13G/A', stale: true, stale_reason: 'not_restated', source_id: 'gleif'"}
        for i, (name, props) in enumerate(owns.items()):
            graph.run_command("CREATE (:Entity {id: $i, name: $i, type: 'company', sec_cik: $c})", {"i": name, "c": f"{400 + i:010d}"})
            self._draw(graph, "Entity", name, props)
        for label, oid in (("Person", "p"), ("VotingGroup", "g"), ("Entity", "nobody")):
            self._draw(graph, label, oid, owns["13G"])
        assert {e["owner"] for held in own_lists._holdings().values() for e in held} == {"13G", "table", "p", "in force", "its table"}
        assert set(own_lists._holdings("0000000400")) == set(own_lists._holdings("13G")) == {"0000000400"}

    @staticmethod
    def _draw(db, label, oid, props):
        props = props if "source_id" in props else props + ", source_id: 'sec-edgar'"
        props = props if "until" in props else props + ", until: null"
        db.run_command(f"MATCH (a:{label} {{id: $i}}), (b:Entity {{id: 'acme'}}) CREATE (a)-[:OWNS {{{props}, source_date: '2026-02-10'}}]->(b)", {"i": oid})

    def test_the_word_of_a_list_is_asked_again_a_quarter_later(self, graph):
        _report()
        _mark(a_list(DEC, (*ACME, 1000)), a_list(JUN, (*ACME, 400)))
        assert _block(_edges(graph)["m"])[:3] == (JUN, 400, 2.0)
        _mark(*THERE, a_list(JUN, (*ACME, 500)), total=10_000)
        assert _block(_edges(graph)["m"]) == (SEP, 400, 4.0, "COM", None, "final_report")

    def test_a_split_since_the_list_leaves_an_earlier_report(self, graph):
        """Nor does the figure of the run before stay: it was of the shares before the split."""
        _report()
        _mark(*THERE)
        res = _mark(*THERE, total=667, then=20_000)
        e = _edges(graph)["m"]
        assert _counts(res) == ({"cleared": 1}, {own_lists.SPLIT: 1}) and (e["stale"], e["reason"], e["pct"]) == (True, "final_report", 5.0)
        assert _block(e) == (None,) * 6

    def test_a_word_is_written_whole(self, graph):
        """Nothing of an earlier one stays beside it, nor the mark it lifts."""
        _report(event_date=SEP, file_date="2026-11-10")                  # as new as the list: its own figure stands
        _mark(*THERE)
        was = _edges(graph)["m"]
        assert _block(was) == (SEP, None, None, None, None, "final_report") and was["stale"] is False
        for left in ("r.own_list_shares = 7", "r.stale = true, r.stale_reason = 'final_report'"):
            graph.run_command(f"MATCH ()-[r:OWNS]->() SET {left}")
            assert _counts(_mark(*THERE))[0]["set"] == 1 and _edges(graph)["m"] == was

    def test_what_stood_till_the_end_stays_beside_it(self, graph):
        _report()
        _mark(a_list(DEC, SOLAR), a_list(JUN, (*ACME, 900)))             # on no list of its time, and on June's
        assert _block(_edges(graph)["m"])[:3] == (JUN, 900, 4.5)
        _mark(a_list(DEC, SOLAR), a_list(JUN, (*ACME, 900)), a_list(SEP, SOLAR), *others(SEP))
        e = _edges(graph)["m"]
        assert (e["until"], e["end_reason"]) == (SEP, "not_in_own_list") and _block(e)[:3] == (JUN, 900, 4.5)

    @pytest.mark.parametrize("report, mark", [
        ({}, ("final_report", DEC, URL)),
        ({"final_report": None, "file_date": "2020-02-10", "event_date": "2019-12-31"}, ("not_restated", "2020-02-10", None))])
    def test_a_report_the_lists_answer_for_no_more_is_dimmed_as_before(self, graph, report, mark):
        _report(**report)
        was = _edges(graph)["m"]
        assert (was["reason"], was["since"], was["stale_url"]) == mark
        _mark(a_list(SEP, (*ACME, 1000)))
        assert _edges(graph)["m"]["stale"] is False
        res = _mark(a_list(SEP, SOLAR, confidential="true"))
        assert _edges(graph)["m"] == was and _counts(res) == ({"cleared": 1}, {own_lists.NOT_PROVED: 1})
        assert res["lines"] == ["Manager m → Acme Corp: dimmed again, " + own_lists.NOT_PROVED]

    def test_shares_an_included_manager_states_itself_are_not_counted_twice(self, graph):
        """Fortress's list names the shares FIG Buyer GP reports by a statement in force."""
        _report()
        lists = a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400, "1,2"), (*ACME, 100), includes={1: "301", 2: "77"})
        _report("sub", event_date=SEP, file_date="2026-11-10", final_report=None, source_url=URL.replace("-000009", "-000010"))
        _mark(*lists)
        assert _block(_edges(graph)["m"])[:3] == (SEP, 100, 0.5)
        only = a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 400, "1,2"), includes={1: "301", 2: "77"})
        assert _counts(_mark(*only)) == ({"cleared": 1}, {own_lists.ANOTHERS: 1})
        graph.run_command("MATCH (:Entity {id: 'sub'})-[r:OWNS]->() SET r.stale = true, r.stale_reason = 'final_report'")
        _mark(*lists)
        assert _block(_edges(graph)["m"])[:3] == (SEP, 500, 2.5)         # … which has run out itself
        for why, said in (("'final_report'", (SEP, 500, 2.5)), ("null", (SEP, 100, 0.5))):       # … and stands by a list's word alone, or not
            graph.run_command(f"MATCH (:Entity {{id: 'sub'}})-[r:OWNS]->() SET r.stale = false, r.own_list_day = '{SEP}', r.own_list_why = {why}")
            _mark(*lists, holder="m")
            assert _block(_edges(graph)["m"])[:3] == said

    def test_the_shares_of_a_company_of_its_own_that_reports_them_itself(self, graph):
        """BlackRock's lists have the shares BlackRock Portfolio Management reports, and do not name it: no row says which."""
        _report()
        _report("sub", event_date=SEP, file_date="2026-11-10", final_report=None, source_url=URL.replace("-000009", "-000010"))
        lists = a_list(DEC, (*ACME, 1000)), a_list(SEP, (*ACME, 900, "1"), (*ACME, 300, "3"), includes={1: "301", 3: "78"})
        _mark(*lists, holder="m")
        assert _block(_edges(graph)["m"])[:3] == (SEP, 1200, 6.0)        # nobody says that they are one house
        graph.run_command("MATCH (m:Entity {id: 'm'}), (s:Entity {id: 'sub'}) CREATE (m)-[:OWNS {source_id: 'sec-edgar', filing_type: 'EX-21'}]->(s)")
        assert _counts(_mark(*lists, holder="m")) == ({"cleared": 1}, {own_lists.ANOTHERS: 1})
        named = lists[0], a_list(SEP, (*ACME, 900, "1"), (*ACME, 300, "3"), includes={1: "301", 3: "77"})
        _mark(*named, holder="m")
        assert _block(_edges(graph)["m"])[:3] == (SEP, 900, 4.5)
        graph.run_command("MATCH (:Entity {id: 'm'})-[r:OWNS]->(:Entity {id: 'sub'}) SET r.until = '2026-06-30'")
        _mark(*lists, holder="m")
        assert _block(_edges(graph)["m"])[:3] == (SEP, 1200, 6.0)        # … any longer

    def test_what_could_not_be_read_keeps_what_it_had(self, graph):
        """A lost record, list, share count or search: the next run asks again, and the others are judged."""
        _report()
        _report("other")
        was = _edges(graph)["m"]
        theirs = [(f[0].replace(ME, "302"), *f[1:]) for f in THERE]
        for lost in ({(ME, "record"): 1}, {(ME, "infotable.xml"): 9}):
            assert _counts(_mark(*THERE, *theirs, lost=lost))[0]["failed"] == 1
            e = _edges(graph)
            assert e["m"] == was and _block(e["other"])[:3] == (SEP, 400, 2.0)

        def down(cik, *a):
            raise httpx.ConnectError("down")
        assert _counts(_mark(*THERE, total=down, holder="m")) == ({"failed": 1}, {}) and _edges(graph)["m"] == was
        assert _counts(_mark(*GONE, fail={ACME[2]: 9}, holder="m"))[0] == {"failed": 1} and _edges(graph)["m"] == was

    def test_a_share_count_half_read_is_none(self, graph):
        from app.scraper import sec_client
        _report()

        def half(cik, *a):
            sec_client._request_lost("https://data.sec.gov/x", None, httpx.ConnectError("down"), False)
            return SharesOutstanding(1000, None, {})
        assert _counts(_mark(*THERE, total=half)) == ({"failed": 1}, {})


def _two_classes(*listed):
    """A company's count with the classes that trade, as its cover has them (`sec_shares.listed_classes`)."""
    return lambda cik, *a: SharesOutstanding(42_000, "2026-10-31", CLASSES, listed=tuple((k, TITLES[k]) for k in listed or TITLES))


BOTH = a_list(SEP, _usd(*CL_A, 1000), _usd(*CL_C, 3000))


class TestTheOtherClassOfACompanyWithTwo:
    """Findings item 474: a statement is about Class A, and the holder's list names its Class C as well."""

    @staticmethod
    def _of_a(owner="m", **kw):
        """1,000 of the 10,000 Class A shares, by a statement in force."""
        _report(owner, **{"final_report": None, "event_date": SEP, "file_date": "2026-11-10", "stake_percent": 10.0, "share_class": "Class A Common Stock",
                          "source_url": URL.replace("-000009", "-000010"), **kw})

    @staticmethod
    def _said(db, *owners):
        """What each holding says of the other classes: [(a class's letter, shares)]; None where nothing is said."""
        said = {r["o"]: r["said"] for r in db.run_command("MATCH (a)-[r:OWNS]->() RETURN a.id AS o, r.other_classes AS said")}
        out = [said[o] and [(own_lists.class_letter(r["class"]), r.get("shares")) for r in other_classes.decode(said[o])]
               for o in owners or ("m",)]
        return out if owners else out[0]

    @staticmethod
    def _told(res):
        return tuple(res[k] for k in ("two_classes", "holders", "asked", "beside", "changed", "failed"))

    def test_the_list_says_what_the_statement_leaves_out(self, graph):
        from app.routers.search import get_full_profile
        from app.scraper import company_share
        self._of_a()
        was = _edges(graph)["m"]
        assert self._told(_mark(BOTH, total=_two_classes(), dry_run=True)) == (1, 1, 0, 1, 1, 0) and self._said(graph) is None
        assert self._told(_mark(BOTH, total=_two_classes())) == (1, 1, 0, 1, 1, 0)
        assert self._said(graph) == [("C", 3000)] and _edges(graph)["m"] == was       # the statement stands as it is
        assert self._told(_mark(BOTH, total=_two_classes())) == (1, 1, 0, 1, 0, 0)
        company_share.mark_issuer("acme", CLASSES, _two_classes()(None))
        graph.run_command("MATCH (e:Entity {id: 'acme'}) SET e.share_classes = 3")
        rel = get_full_profile("acme")["owners"][0]["relationship"]
        assert rel["views"]["ownership"] == {"pct": 9.5238, "basis": "company", "type": "minority", "classes": [
            {"name": "Class A", "pct": 10.0, "shares": 1000},
            {"name": "Class C", "pct": 10.0, "shares": 3000, "day": SEP, "url": own_lists.other_classes.told(graph.run_command(
                "MATCH ()-[r:OWNS]->() RETURN r.other_classes AS s")[0]["s"])[0]["url"]}]}
        assert other_classes.PROP not in rel

    def test_a_company_with_one_class_that_trades_is_not_asked_about(self, graph):
        self._of_a()
        assert self._told(_mark(BOTH, total=_two_classes("A"))) == (0, 1, 0, 0, 0, 0) and self._said(graph) is None

        def of_another_it_gives_no_count(cik, *a):
            return SharesOutstanding(42_000, "2026-10-31", CLASSES, listed=(("A", TITLES["A"]), ("D", "Class D Common Stock")))
        assert self._told(_mark(BOTH, total=of_another_it_gives_no_count)) == (0, 1, 0, 0, 0, 0)
        _mark(BOTH, total=_two_classes())
        assert self._told(_mark(BOTH, total=_two_classes("A"))) == (0, 1, 0, 0, 1, 0) and self._said(graph) is None       # … nor says any more

    def test_a_company_that_states_no_count_of_its_shares_does_not_end_the_step(self, graph):
        self._of_a()
        with patch.object(sec_shares, "_shares_outstanding_from_cover", lambda cik, *a: None):
            assert self._told(_mark(BOTH, total=lambda cik, *a: None)) == (0, 1, 0, 0, 0, 0)

    @pytest.mark.parametrize("lost", ["cover", "record", "list"])
    def test_what_could_not_be_read_keeps_what_it_had(self, graph, lost):
        self._of_a()
        _mark(BOTH, total=_two_classes())

        def down(cik, *a):
            raise httpx.ConnectError("down")
        res = _mark(BOTH, total=down if lost == "cover" else _two_classes(),
                    lost={"record": {(ME, "record"): 1}, "list": {(ME, "infotable.xml"): 9}}.get(lost, {}))
        assert (res["failed"], res["changed"]) == (int(lost != "cover"), 0) and self._said(graph) == [("C", 3000)]

    def test_a_list_that_tells_no_more_takes_its_word_back(self, graph):
        self._of_a()
        _mark(BOTH, total=_two_classes())
        assert self._told(_mark(a_list(SEP, SOLAR), total=_two_classes()))[3:] == (0, 1, 0) and self._said(graph) is None

    def test_which_statements_are_asked_about(self, graph):
        """A 13D/G in force and a row of the company's own table; not an insider's form, a manager's list, one that has ended
        or is dimmed for another reason, nor one of another security."""
        kinds = {"13D/A": {}, "DEF 14A": {"shares": None}, "Form 4": {}, "13F": {}, "ended": {"filing_type": "13G", "until": "2026-10-01"},
                 "preferred": {"share_class": "Class A Preferred Stock"}, "dimmed": {"filing_type": "13G"}}
        for i, (kind, kw) in enumerate(kinds.items()):
            graph.run_command("CREATE (:Entity {id: $i, name: $i, type: 'company', sec_cik: $c})", {"i": kind, "c": f"{400 + i:010d}"})
            self._of_a(kind, **{"filing_type": kind, "source_url": URL.replace("-000009", f"-0001{i:02d}"), **kw})
        graph.run_command("MATCH (:Entity {id: 'dimmed'})-[r:OWNS]->() SET r.stale = true, r.stale_reason = '13f_not_confirmed'")
        asked = {e["owner"] for held in own_lists._holdings().values() for e in held}
        assert asked == {"13D/A", "DEF 14A"} and set(own_lists._holdings("0000000400")) == {"0000000400"}

    def test_beside_a_last_report_that_stands_with_its_own_figure(self, graph):
        """One as new as the list. An older one gets the count of the list, which is of both classes already."""
        self._of_a(final_report=SEP)
        res = _mark(BOTH, total=_two_classes())
        assert (res["there"], res["beside"]) == (1, 1) and self._said(graph) == [("C", 3000)]
        older = a_list(DEC, _usd(*CL_A, 1000)), BOTH
        graph.run_command("MATCH ()-[r:OWNS]->() SET r.own_list_day = null, r.own_list_why = null, r.stale = true, r.stale_reason = 'final_report', "
                          f"r.event_date = '{DEC}', r.source_date = '2026-02-10'")
        assert self._told(_mark(*older, total=_two_classes()))[2:] == (1, 0, 1, 0)
        assert self._said(graph) is None and _block(_edges(graph)["m"])[:3] == (SEP, 4000, 9.5238)

    def test_the_numbers_come_from_all_statements_about_the_company(self, graph):
        """The list writes "COM" for both, and another holder's cover names the class of one number."""
        self._of_a()
        self._of_a("other", source_url=URL.replace("-000009", "-000302"))
        graph.run_command(f"MATCH (:Entity {{id: 'other'}})-[r:OWNS]->() SET r.cover_cusip = '{ACME[2]}'")
        _mark(a_list(SEP, _usd(*ACME, 1000), _usd(ACME[0], "COM", CL_C[2], 3000)), total=_two_classes())
        assert self._said(graph, "m", "other") == [[("C", 3000)], None]


BEFORE, LATER = a_list(MAR, (*ACME, 1000)), a_list(SEP, (*ACME, 400))


class TestAStatementInForce:
    """Findings item 493: a statement of March speaks for today, and the holder's list of September knows more."""

    @staticmethod
    def _in_force(owner="m", **kw):
        _report(owner, **{"final_report": None, "event_date": MAR, "file_date": "2026-05-10", **kw})

    @staticmethod
    def _told(res):
        return tuple(res[k] for k in ("holders", "asked", "in_force", "newer", "newer_changed", "gone", "failed")), dict(res["stand"])

    def test_the_lists_figure_stands_beside_it(self, graph):
        self._in_force()
        was = _edges(graph)["m"]
        assert self._told(_mark(BEFORE, LATER, dry_run=True)) == ((1, 0, 1, 1, 1, 0, 0), {}) and _edges(graph)["m"] == was
        res = _mark(BEFORE, LATER)
        e = _edges(graph)["m"]
        assert self._told(res) == ((1, 0, 1, 1, 1, 0, 0), {}) and _counts(res) == ({}, {})
        assert res["lines"] == ["Manager m: 0 of 0 by its list of 2026-09-30, and 1 whose statement is older"]
        assert _block(e) == (SEP, 400, 2.0, "COM", None, None) and e["url"].endswith("0000000301-26-000001-index.htm")
        assert {k: v for k, v in e.items() if k != "url" and k not in BLOCK} == {k: v for k, v in was.items() if k != "url" and k not in BLOCK}
        assert self._told(_mark(BEFORE, LATER)) == ((1, 0, 1, 1, 0, 0, 0), {})
        # … and the next quarter's, or another share total
        assert self._told(_mark(BEFORE, LATER, total=19_000)) == ((1, 0, 1, 1, 1, 0, 0), {}) and _edges(graph)["m"]["percent"] == 2.1053

    def test_a_word_taken_back_leaves_the_statements_own_figure(self, graph):
        self._in_force()
        was = _edges(graph)["m"]
        for lists, why in (((a_list(MAR, (*ACME, 1100)), LATER), own_lists.NOT_ALIKE), ((BEFORE, a_list(SEP, SOLAR, confidential="true")), own_lists.NOT_PROVED)):
            _mark(BEFORE, LATER)
            res = _mark(*lists)
            assert self._told(res) == ((1, 0, 1, 0, 1, 0, 0), {why: 1}) and _edges(graph)["m"] == was
            assert res["lines"] == [f"Manager m → Acme Corp: its statement's own figure again, {why}"]
        _mark(BEFORE, LATER)
        graph.run_command("MATCH ()-[r:OWNS]->() SET r.event_date = '2026-10-15'")          # corrected: it is the newer one
        res = _mark(BEFORE, LATER)
        assert self._told(res) == ((1, 0, 0, 0, 1, 0, 0), {}) and _block(_edges(graph)["m"]) == (None,) * 6
        assert res["lines"] == ["Manager m → Acme Corp: its statement's own figure again, the newer one"]

    def test_what_the_lists_name_no_longer_has_ended(self, graph):
        self._in_force()
        res = _mark(BEFORE, a_list(JUN, SOLAR), *others(JUN))
        e = _edges(graph)["m"]
        assert (e["until"], e["end_reason"], e["pct"], _block(e)) == (JUN, "not_in_own_list", 5.0, (None,) * 6)
        assert self._told(res) == ((1, 0, 1, 0, 0, 1, 0), {}) and res["lines"] == [f"Manager m → Acme Corp: ended by {JUN}, the first list without it"]

    @pytest.mark.parametrize("filed_figure_only", [True, False])               # the holder's scrape, the company's
    def test_its_end_stands_when_the_statement_is_read_again(self, graph, filed_figure_only):
        self._in_force()
        _mark(BEFORE, a_list(JUN, SOLAR), *others(JUN))
        self._in_force(filed_figure_only=filed_figure_only)
        assert (_edges(graph)["m"]["until"], _edges(graph)["m"]["end_reason"]) == (JUN, "not_in_own_list")

    def test_which_ones_a_list_tells_something_else_of(self, graph):
        """One that may count shares to come gets the count of those it holds, and in a company with two classes
        that trade the list tells the other one."""
        self._in_force(counts_unissued=True)
        res = _mark(BEFORE, LATER)
        assert self._told(res) == ((1, 0, 0, 0, 0, 0, 0), {}) and (res["issued"], _block(_edges(graph)["m"])) == (1, (None,) * 6)
        graph.run_command("MATCH ()-[r:OWNS]->() DELETE r")
        self._in_force(share_class="Class A Common Stock", stake_percent=10.0)
        res = _mark(a_list(MAR, _usd(*CL_A, 1000)), a_list(SEP, _usd(*CL_A, 400), _usd(*CL_C, 3000)), total=_two_classes())
        assert self._told(res) == ((1, 0, 0, 0, 0, 0, 0), {}) and (res["beside"], _block(_edges(graph)["m"])) == (1, (None,) * 6)

    def test_in_a_company_with_one_class_that_trades_it_counts(self, graph):
        """Of the whole company, its founders' Class B among the shares."""
        self._in_force(share_class="Class A Common Stock", stake_percent=10.0)
        _mark(a_list(MAR, _usd(*CL_A, 1000)), a_list(SEP, _usd(*CL_A, 420)), total=_two_classes("A"))
        assert _block(_edges(graph)["m"]) == (SEP, 420, 1.0, "CL A", None, None)

    def test_its_total_is_the_newest_it_was_divided_by(self, graph):
        """Wix: the company counts its shares once a year, and a holder who reported since knows that there are fewer."""
        self._in_force(stake_percent=5.9, filed_stake_percent=4.9, shares_outstanding=16_950, denominator_date="2026-11-23")
        res = _mark(BEFORE, LATER)
        assert self._told(res)[1] == {own_lists.OTHER_TOTAL: 1} and _block(_edges(graph)["m"]) == (None,) * 6
        graph.run_command("MATCH ()-[r:OWNS]->() SET r.denominator_date = '2026-10-15'")     # before the company's count
        assert self._told(_mark(BEFORE, LATER))[0][3] == 1 and _edges(graph)["m"]["percent"] == 2.0

    @pytest.mark.parametrize("lost", ["cover", "count", "record", "list"])
    def test_what_could_not_be_read_keeps_what_it_had(self, graph, lost):
        self._in_force(share_class="Class A Common Stock" if lost == "cover" else "Common Stock")
        _mark(BEFORE, LATER)
        was = _edges(graph)["m"]
        assert was["day"] == SEP

        def down(cik, *a):
            raise httpx.ConnectError("down")
        res = _mark(a_list(MAR, (*ACME, 1100)), LATER, total=down if lost in ("cover", "count") else 20_000,
                    lost={"record": {(ME, "record"): 1}, "list": {(ME, "infotable.xml"): 9}}.get(lost, {}))
        assert res["failed"] == int(lost != "cover") and _edges(graph)["m"] == was

    def test_the_same_statement_read_again_keeps_it(self, graph):
        self._in_force()
        _mark(BEFORE, LATER)
        was = _edges(graph)["m"]
        self._in_force()
        assert _edges(graph)["m"] == was
        self._in_force(file_date="2026-08-10", event_date=JUN, shares=800, stake_percent=4.0, source_url=URL.replace("-000009", "-000011"))
        assert _block(_edges(graph)["m"]) == (None,) * 6

    @pytest.mark.parametrize("by", ["the writer", "the pass that dims"])
    def test_once_the_statement_has_run_out_it_is_held_against_the_lists_anew(self, graph, monkeypatch, by):
        from app.scraper import maintenance, sec_writer
        self._in_force()
        _mark(BEFORE, LATER)
        years_on = "2031-06-01"
        if by == "the writer":
            monkeypatch.setattr(sec_writer, "today", lambda: years_on)
            self._in_force()
        else:
            assert maintenance.mark_not_restated(DAY)["marked"] == 0 and _edges(graph)["m"]["day"] == SEP
            assert maintenance.mark_not_restated(years_on)["marked"] == 1
        e = _edges(graph)["m"]
        assert (e["stale"], e["reason"]) == (True, "not_restated") and _block(e) == (None,) * 6
        _mark(BEFORE, LATER)
        assert _block(_edges(graph)["m"]) == (SEP, 400, 2.0, "COM", None, "not_restated")

    def test_it_speaks_for_the_shares_in_the_sums_and_on_the_page(self, graph):
        from app.routers.search import get_full_profile
        self._in_force()
        self._in_force("other", stake_percent=7.0, shares=1400, source_url=URL.replace("-000009", "-000302"))
        _mark(BEFORE, LATER)
        p = get_full_profile("acme")
        views = next(o for o in p["owners"] if o["owner"]["id"] == "m")["relationship"]["views"]
        assert {v["pct"] for v in views.values()} == {2.0} and views["ownership"]["basis"] == "listed"
        assert p["ownership"]["disclosed_pct"] == 9.0
        then = get_full_profile("acme", as_of="2026-08-01")
        assert then["ownership"]["disclosed_pct"] == 12.0


LESS = a_list(SEP, (*ACME, 600))


class TestTheLineOfTheFilingGroup:
    """Findings item 493: of a joint 13D the company's page lists the group's line and not its filer's, so the filer's list has
    to speak there too. SoftBank's page said 7.3 % of ESS Tech, and ESS Tech's still 20.2."""

    AT_THE_COMPANY = URL.replace("/data/900/", "/data/500/")

    def _joint(self, db, **kw):
        props = {"filing_type": "13G/A", "source_url": self.AT_THE_COMPANY, "source_date": "2026-05-10", "event_date": MAR, "bloc_percent": 5.0,
                 "voting_shares": 1000, "share_class": "Common Stock", "ownership_type": "minority", "source_id": "sec-edgar", "stale": False, **kw}
        kind = props.pop("kind", "joint_filing")
        db.run_command("CREATE (:VotingGroup {id: 'g', name: 'Joint filing · Manager m and 1 affiliate', type: 'voting_group', kind: $k})", {"k": kind})
        db.run_command(f"MATCH (a:VotingGroup {{id: 'g'}}), (b:Entity {{id: 'acme'}}) CREATE (a)-[:OWNS {{{', '.join(f'{k}: ${k}' for k in props)}, until: null}}]->(b)", props)

    def test_it_gets_the_word_its_filer_s_line_gets(self, graph):
        from app.routers.search import get_full_profile
        TestAStatementInForce._in_force()
        self._joint(graph)
        _mark(BEFORE, LATER, dry_run=True)
        assert _block(_edges(graph)["g"]) == (None,) * 6
        _mark(BEFORE, LATER)
        e = _edges(graph)
        assert _block(e["g"]) == _block(e["m"]) == (SEP, 400, 2.0, "COM", None, None) and e["g"]["url"] == e["m"]["url"]
        page = get_full_profile("acme")
        [line] = page["owners"]
        assert line["owner"]["id"] == "g" and {v["pct"] for v in line["relationship"]["views"].values()} == {2.0}
        assert page["ownership"]["views"]["ownership"]["disclosed_pct"] == 2.0
        _mark(BEFORE, LATER, total=19_000)
        assert _edges(graph)["g"]["percent"] == 2.1053
        _mark(a_list(MAR, (*ACME, 1100)), LATER)                  # … and loses it with that one
        assert _block(_edges(graph)["g"]) == (None,) * 6 and not _edges(graph)["g"]["stale"]

    def test_an_old_report_s_too(self, graph):
        _report()
        self._joint(graph, event_date=DEC, source_date="2026-02-10", stale=True, stale_reason="final_report")
        _mark(*THERE)
        e = _edges(graph)["g"]
        assert _block(e) == (SEP, 400, 2.0, "COM", None, "final_report") and (e["stale"], e["reason"]) == (False, None)

    def test_it_ends_with_it(self, graph):
        TestAStatementInForce._in_force()
        self._joint(graph)
        _mark(BEFORE, a_list(JUN, SOLAR), *others(JUN))
        assert {(e["until"], e["end_reason"]) for e in _edges(graph).values()} == {(JUN, "not_in_own_list")}

    def test_of_shares_it_only_votes_what_it_owns_counts(self, graph):
        TestAStatementInForce._in_force()
        self._joint(graph, voting_shares=1500, bloc_percent=7.5, shares=1000)
        _mark(BEFORE, LATER)
        assert _block(_edges(graph)["g"]) == (SEP, 400, 2.0, "COM", None, None)

    @pytest.mark.parametrize("other", [
        {"voting_shares": 1500, "bloc_percent": 7.5},               # who signs with it holds more
        {"voting_shares": 900, "bloc_percent": 4.5}, {"source_url": AT_THE_COMPANY.replace("000009", "000008")}, {"kind": "voting_pact", "shares": 1000},
        {"source_url": None}])
    def test_another_statement_or_more_shares_are_not_its(self, graph, other):
        TestAStatementInForce._in_force()
        self._joint(graph, **other)
        _mark(BEFORE, LATER)
        assert _edges(graph)["m"]["percent"] == 2.0 and _block(_edges(graph)["g"]) == (None,) * 6

    @pytest.mark.parametrize("second", ["sub", "other"])           # asked before the one with a list, and after it
    @pytest.mark.parametrize("lists, word", [((BEFORE, LATER), (2.0, None)), ((BEFORE, a_list(JUN, SOLAR), *others(JUN)), (None, JUN))])
    def test_of_two_who_filed_it_the_one_with_a_list_speaks(self, graph, lists, word, second):
        for who in ("m", second):
            TestAStatementInForce._in_force(who)
        self._joint(graph)
        for _ in range(2):
            _mark(*lists)
            assert {who: (e["percent"], e["until"]) for who, e in _edges(graph).items()} == {"m": word, "g": word, second: (None, None)}


class TestHowManyOfTheSharesAreIssued:
    """Findings item 252: a statement in force counts shares its holder may still receive, and does not say how many."""

    @staticmethod
    def _in_force(owner="m", **kw):
        """5 %, 1,000 shares on 31 August 2026."""
        _report(owner, **{"final_report": None, "event_date": "2026-08-31", "file_date": "2026-09-08", "counts_unissued": True, **kw})

    @staticmethod
    def _held(db, owner="m"):
        """(the issued shares, their percentage, the day of the list); the address is there where the day is."""
        [r] = db.run_command("MATCH (:Entity {id: $o})-[r:OWNS]->() RETURN r.held_shares AS n, r.held_percent AS pct, r.held_day AS day, r.held_url AS url",
                             {"o": owner})
        assert bool(r["day"]) == bool(r["url"])
        return r["n"], r["pct"], r["day"]

    @staticmethod
    def _told(res):
        return tuple(res[k] for k in ("holders", "asked", "issued", "issued_changed", "failed"))

    def test_the_newest_list_says_it(self, graph):
        self._in_force()
        was = _edges(graph)["m"]
        assert self._told(_mark(LESS, dry_run=True)) == (1, 0, 1, 1, 0) and self._held(graph) == (None,) * 3
        assert self._told(_mark(LESS)) == (1, 0, 1, 1, 0)
        assert self._held(graph) == (600, 3.0, SEP) and _edges(graph)["m"] == was       # the statement stands as it is
        assert self._told(_mark(LESS)) == (1, 0, 1, 0, 0)
        assert self._told(_mark(LESS, total=24_000)) == (1, 0, 1, 1, 0) and self._held(graph)[:2] == (600, 2.5)

    def test_what_it_says_no_longer_goes(self, graph):
        """A newer list has all that was reported; or the statement has run out, and the list's figure stands for it."""
        self._in_force()
        _mark(LESS)
        assert self._told(_mark(a_list(SEP, (*ACME, 1000)))) == (1, 0, 0, 1, 0) and self._held(graph) == (None,) * 3
        _mark(LESS)
        graph.run_command("MATCH ()-[r:OWNS]->() SET r.stale = true, r.stale_reason = 'not_restated'")
        assert self._told(_mark(a_list(JUN, (*ACME, 1000)), LESS)) == (1, 1, 0, 1, 0)
        assert self._held(graph) == (None,) * 3 and _block(_edges(graph)["m"])[:3] == (SEP, 600, 3.0)

    def test_what_the_statement_says_itself_stands(self, graph):
        self._in_force(held_shares=700, held_percent=3.5)
        assert self._told(_mark(LESS)) == (1, 0, 0, 0, 0) and self._held(graph) == (700, 3.5, None)

    def test_until_a_later_list_says_otherwise(self, graph):
        """Its own count is kept beside, and stands again when a list says nothing (findings item 491)."""
        june, hidden = a_list(JUN, (*ACME, 700)), a_list(SEP, (*ACME, 600), confidential="true")
        for statement in (700, None):
            self._in_force(held_shares=700, held_percent=3.5)
            assert self._told(_mark(june, LESS)) == (1, 0, 1, 1, 0) and self._held(graph) == (600, 3.0, SEP)
            self._in_force(held_shares=statement, held_percent=statement and 3.5)       # read again, with the answer about it or without
            assert self._told(_mark(june, LESS)) == (1, 0, 1, 0, 0) and self._held(graph) == (600, 3.0, SEP)
            assert self._told(_mark(june, hidden, dry_run=True)) == (1, 0, 0, 1, 0) and self._held(graph)[0] == 600
            assert self._told(_mark(june, hidden, total=28_000)) == (1, 0, 0, 1, 0) and self._held(graph) == (700, 2.5, None)
            assert self._told(_mark(june, hidden)) == (1, 0, 0, 0, 0)

    def test_an_answer_that_comes_after_the_list_is_kept_beside_it(self, graph):
        self._in_force()
        _mark(a_list(JUN, (*ACME, 500)), LESS)
        assert self._held(graph) == (600, 3.0, SEP)
        self._in_force(held_shares=700, held_percent=3.5)
        assert self._held(graph) == (600, 3.0, SEP)
        _mark(a_list(JUN, (*ACME, 500)), LESS)                             # … and the two do not count alike
        assert self._held(graph) == (700, 3.5, None)

    def test_who_is_asked(self, graph):
        """Every holder with a number whose statement is in force; no filing group, which files no list."""
        graph.run_command("CREATE (:VotingGroup {id: 'g', sec_cik: '0000000306'})")
        graph.run_command("MATCH (a:VotingGroup {id: 'g'}), (b:Entity {id: 'acme'}) CREATE (a)-[:OWNS {source_id: 'sec-edgar', filing_type: '13D', "
                          "until: null, source_date: '2026-09-08', counts_unissued: true}]->(b)")
        self._in_force()
        self._in_force("other", counts_unissued=False)
        self._in_force("sub", until="2026-10-01")
        assert set(own_lists._holdings()) == {"0000000301", "0000000302"}
        graph.run_command("MATCH (:Entity {id: 'other'})-[r:OWNS]->() SET r.held_shares = 1, r.held_day = '2026-06-30', r.held_url = 'x'")
        assert self._told(_mark(holder="other")) == (1, 0, 0, 1, 0) and self._held(graph, "other") == (None,) * 3     # a word of before is taken back

    def test_a_company_with_several_classes_is_none_to_ask_about(self, graph):
        """What the count adds may be another class of it, which is issued. That its second class trades is not needed."""
        self._in_force(share_class="Class A Common Stock")
        lists = a_list(SEP, _usd(*CL_A, 600))
        assert self._told(_mark(lists, total=_two_classes("A"))) == (1, 0, 0, 0, 0)
        graph.run_command("MATCH ()-[r:OWNS]->() SET r.held_shares = 600, r.held_percent = 3.0, r.held_day = '2026-06-30', r.held_url = 'x'")
        assert self._told(_mark(lists, total=_two_classes("A"))) == (1, 0, 0, 1, 0) and self._held(graph) == (None,) * 3

    @pytest.mark.parametrize("classes, table, issued", [(("A",), None, 0), ((), None, 1), ((), True, 0)])
    def test_its_cover_tells_the_classes_where_edgars_count_names_none(self, graph, classes, table, issued):
        """A statement on "Class A" of a company that has no other class is on its shares. The company's own
        ``table`` knows one its cover does not count: Mobileye's."""
        self._in_force(share_class="Class A Common Stock")
        graph.run_command("MATCH (e:Entity {id: 'acme'}) SET e.votes_by_class = $v", {"v": table})
        cover = _two_classes("A")(None) if classes else SharesOutstanding(20_000, "2026-10-31", {"A": 20_000.0})
        with patch.object(sec_shares, "_shares_outstanding_from_cover", lambda cik, *a: cover):
            assert self._told(_mark(a_list(SEP, _usd(*CL_A, 600)))) == (1, 0, issued, issued, 0)

    @pytest.mark.parametrize("lost", ["cover", "count", "record", "list"])
    def test_what_could_not_be_read_keeps_what_it_had(self, graph, lost):
        self._in_force(share_class="Class A Common Stock" if lost == "cover" else "Common Stock")
        graph.run_command("MATCH ()-[r:OWNS]->() SET r.held_shares = 500, r.held_percent = 2.5, r.held_day = '2026-06-30', r.held_url = 'x'")

        def down(cik, *a):
            raise httpx.ConnectError("down")
        res = _mark(LESS, total=down if lost in ("cover", "count") else 20_000,
                    lost={"record": {(ME, "record"): 1}, "list": {(ME, "infotable.xml"): 9}}.get(lost, {}))
        assert res["failed"] == int(lost != "cover") and self._held(graph) == (500, 2.5, JUN)

    def test_a_manager_whose_lists_leave_some_out_of_most_holdings(self, graph):
        """Vanguard Capital Management's have about 85 % of what it reports: what one of them lacks is no warrant."""
        self._in_force()
        _report(company="solar", event_date=JUN, file_date="2026-08-10", source_url=URL.replace("-000009", "-000010"))
        rows = a_list(JUN, (*SOLAR[:3], 850), (*ACME, 600)), a_list(SEP, (*SOLAR[:3], 850), (*ACME, 600))
        res = _mark(*rows)
        assert _block(_edges(graph, "solar")["m"])[4] is True and self._told(res) == (1, 1, 0, 0, 0)
        whole = a_list(JUN, (*SOLAR[:3], 1000), (*ACME, 600)), rows[1]
        assert self._told(_mark(*whole)) == (1, 1, 1, 1, 0)
        # … which another count with shares still to be issued does not show: the list has less than it for that reason
        graph.run_command("MATCH ()-[r:OWNS]->(:Entity {id: 'solar'}) SET r.counts_unissued = true")
        graph.run_command("MATCH (e:Entity {id: 'acme'}) SET e.name = 'acme corp'")            # asked after the other one
        assert self._told(_mark(*rows)) == (1, 1, 1, 0, 0) and _block(_edges(graph, "solar")["m"])[4] is True

    def test_one_part_beside_as_many_wholes_is_no_such_manager(self, graph):
        """Morgan Stanley's lists lack some of two holdings of sixteen."""
        self._in_force()
        third = ("MICROSOFT CORP", "COM", "594918104")
        graph.run_command("CREATE (:Entity {id: 'third', name: 'Microsoft Corp', type: 'company', sec_cik: '0000000500', cusip: $u})", {"u": third[2]})
        for company, accession in (("solar", "-000010"), ("third", "-000011")):
            _report(company=company, event_date=JUN, file_date="2026-08-10", source_url=URL.replace("-000009", accession))
        rows = [a_list(day, (*SOLAR[:3], 850), (*third, 1000), (*ACME, 600)) for day in (JUN, SEP)]
        graph.run_command("MATCH (e:Entity {id: 'acme'}) SET e.name = 'zacme corp'")           # asked last in any case
        assert self._told(_mark(*rows)) == (1, 2, 1, 1, 0)
        assert [_block(_edges(graph, company)["m"])[4] for company in ("solar", "third")] == [True, None]

    def test_the_company_adds_what_is_issued(self, graph):
        """And says of how many holders nobody knows it."""
        from app.routers.search import get_full_profile
        self._in_force()
        self._in_force("other", source_url=URL.replace("-000009", "-000302"))
        _mark(LESS)
        p = get_full_profile("acme")
        rel = next(o for o in p["owners"] if o["owner"]["id"] == "m")["relationship"]
        assert rel["views"]["ownership"]["held"] == {"pct": 3.0, "shares": 600, "day": SEP, "url": rel["held_url"]} and rel["stake_percent"] == 5.0
        assert rel["held_url"].endswith("0000000301-26-000000-index.htm")
        own = p["ownership"]["views"]["ownership"]
        assert (own["disclosed_pct"], own["held_owners"], own["unissued_owners"]) == (8.0, 1, 1)


class TestTheWritersAfterIt:
    def test_the_same_report_read_again_keeps_it_and_another_does_not(self, graph):
        _report()
        _mark(*THERE)
        before = _edges(graph)["m"]
        _report()
        assert _edges(graph)["m"] == before and before["stale"] is False
        newer = URL.replace("-000009", "-000011")
        _report(file_date="2026-08-10", event_date=JUN, stake_percent=3.0, shares=600, final_report=JUN, source_url=newer)
        e = _edges(graph)["m"]
        assert _block(e) == (None,) * 6 and (e["pct"], e["reason"], e["since"]) == (3.0, "final_report", JUN)

    @pytest.mark.parametrize("filed_figure_only", [True, False])               # the holder's scrape, the company's
    def test_an_end_by_the_lists_stands_on_either_side(self, graph, filed_figure_only):
        _report()
        _mark(*GONE)
        _report(filed_figure_only=filed_figure_only)
        e = _edges(graph)["m"]
        assert (e["until"], e["end_reason"], e["stale"]) == (JUN, "not_in_own_list", False) and e["end_url"]

    def test_a_new_report_after_the_end_is_another_spell(self, graph):
        _report()
        _mark(*GONE)
        _report(file_date="2026-11-12", event_date=SEP, stake_percent=6.0, shares=1200, final_report=None, source_url=URL.replace("-000009", "-000012"))
        spells = graph.run_command("MATCH (:Entity {id: 'm'})-[r:OWNS]->() RETURN r.until AS until, r.stake_percent AS pct ORDER BY pct")
        assert [(s["until"], s["pct"]) for s in spells] == [(JUN, 5.0), (None, 6.0)]

    def test_the_pass_that_dims_leaves_it(self, graph):
        from app.scraper.maintenance import mark_not_restated
        _report(final_report=None, file_date="2020-02-10", event_date="2019-12-31")
        _mark(a_list(SEP, (*ACME, 1000)))
        graph.run_command("MATCH ()-[r:OWNS]->() SET r.filed_stake_percent = 5.0, r.stake_percent = 4.2, r.denominator_date = '2026-10-31'")
        res = mark_not_restated(DAY)
        e = _edges(graph)["m"]
        assert (res["marked"], res["as_filed"]) == (0, 1) and (e["stale"], e["pct"]) == (False, 5.0)


class TestWhatThePagesRead:
    def _profile(self, **kw):
        from app.routers.search import get_full_profile
        return get_full_profile("acme", **kw)

    def _views(self, p, owner="m"):
        return next(o for o in p["owners"] if o["owner"]["id"] == owner)["relationship"]["views"]

    def test_the_lists_figure_counts_from_its_day_on(self, graph):
        _report("other", final_report=None, event_date=SEP, file_date="2026-11-10", stake_percent=7.0, shares=1400)
        _report()
        assert self._profile()["ownership"]["disclosed_pct"] == 7.0              # a dimmed report is in no sum
        _mark(*THERE)
        p = self._profile()
        assert self._views(p)["ownership"]["pct"] == self._views(p)["voting"]["pct"] == 2.0 and self._views(p)["ownership"]["basis"] == "listed"
        assert p["ownership"]["disclosed_pct"] == 9.0 and p["ownership"]["views"]["ownership"]["free_float_pct"] == 91.0
        then = self._profile(as_of="2026-07-01")
        assert self._views(then)["ownership"] == {"pct": 5.0, "basis": "filed", "type": "minority"}

    def test_votes_by_class_are_no_second_class_of_shares(self, graph):
        """Restaurant Brands' table gives one share with votes beside the "Common Shares", its cover counts these
        alone: the list's figure and a filed one add up. A second class on the cover, and they do not."""
        _report("other", final_report=None, event_date=SEP, file_date="2026-11-10", stake_percent=7.0, shares=1400)
        _report()
        _mark(*THERE)
        for classes, total in ((None, 9.0), (2, None)):
            graph.run_sql("UPDATE Entity SET votes_by_class = true, share_classes = :n WHERE id = 'acme'", {"n": classes})
            own = self._profile()["ownership"]["views"]["ownership"]
            assert (own["disclosed_pct"], own["multi_class"]) == (total, total is None)

    def test_the_timeline_says_why_it_ended_and_names_the_list(self, graph):
        from app.timeline import ownership_history_of
        _report()
        _mark(*GONE)
        [line] = [e for e in ownership_history_of("acme")[0] if e["kind"] == "ownership_in"]
        assert (line["until"], line["until_reason"], line["source_url"]) == (JUN, "not_in_own_list", URL)
        assert line["until_source_url"].endswith("0000000301-26-000001-index.htm")

    def test_an_owner_by_its_list_controls_no_other_by_its_old_report(self, graph):
        """A report of 68 % years ago, and a list of today with 2: the other owner's shares are not counted in its."""
        from app.ownership_summary import _controls_among
        _report(stake_percent=68.0, ownership_type="majority")
        assert _controls_among(["m", "acme"]) == {"acme": {"m"}}
        _mark(*THERE)
        assert _controls_among(["m", "acme"]) == {}

    def test_the_holders_own_page_says_the_same(self, graph):
        from app.routers.search import get_full_profile
        from app.subsidiary_tree import subsidiary_tree_of
        _report()
        _mark(*THERE)
        held = get_full_profile("m")["subsidiaries"][0]["relationship"]
        assert (held["views"]["ownership"]["pct"], held["stake_percent"], held["own_list_shares"]) == (2.0, 5.0, 400)
        assert subsidiary_tree_of("m")["edges"][0]["relationship"]["views"]["ownership"]["pct"] == 2.0
