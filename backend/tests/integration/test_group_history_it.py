"""The parties a 13D group had, from its older statements, against a real
ArcadeDB (findings item 339, option B1). Vail Resorts, 2026: Oasis Management
and Seth Fischer filed with Bryce Roberts and Picabo Street in September, with
M. Ashton Hudson and Robert Chapek until November, and alone in December — and a
rebuild read December's alone. Only EDGAR is mocked."""
from unittest.mock import patch

import httpx
import pytest

from app.config import settings
from app.scraper import group_history, ownership_filings, runner_sec, sec_13dg, sec_client, sec_lookup
from tests.scraper.group_history_docs import ISSUER, ISSUER_NAME, party, schedule, submissions

pytestmark = pytest.mark.integration

VAIL, SID = f"sec:{ISSUER}", "sec-edgar"
OASIS, FISCHER = party("Oasis Management Co Ltd.", "0001582090", "OO"), party("Seth Fischer", "0001582091")
HUDSON, CHAPEK = party("M. Ashton Hudson"), party("Robert Chapek")
ROBERTS, STREET = party("Bryce Roberts"), party("Picabo Street")
DEC, NOV, SEP = "0001104659-26-000012", "0001104659-26-000011", "0001104659-26-000009"
DOCS = {DEC: schedule("0001582090", OASIS, FISCHER), NOV: schedule("0001582090", OASIS, FISCHER, HUDSON, CHAPEK),
        SEP: schedule("0001582090", OASIS, FISCHER, HUDSON, CHAPEK, ROBERTS, STREET)}
FILED = [("SCHEDULE 13D/A", "2026-12-22", DEC), ("SCHEDULE 13D/A", "2026-11-03", NOV), ("SCHEDULE 13D", "2026-09-29", SEP)]


class Edgar:
    """Documents by accession; what was asked for, and what is lost. ``names``:
    EDGAR's own record of a filer's number."""

    def __init__(self, docs, filed):
        self.docs, self.filed, self.asked, self.lost, self.names = dict(docs), list(filed), [], set(), {}

    def text(self, url, *a, **k):
        for acc, doc in self.docs.items():
            if acc.replace("-", "") in url:
                self.asked.append(acc)
                if acc in self.lost:
                    exc = httpx.ReadTimeout("stalled")
                    sec_client._request_lost(url, None, exc, True)
                    raise exc
                return doc
        raise httpx.HTTPStatusError("404", request=httpx.Request("GET", url), response=httpx.Response(404))

    def record(self, cik, *a, **k):
        if str(cik).zfill(10) == ISSUER:
            return submissions(*self.filed)
        if cik in self.lost:
            exc = httpx.ReadTimeout("stalled")
            sec_client._request_lost(f"https://data.sec.gov/submissions/CIK{cik}.json", None, exc, True)
            raise exc
        return {"name": self.names.get(cik, ""), "formerNames": [], "filings": {"recent": {}, "files": []}}


@pytest.fixture
def edgar(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    e = Edgar(DOCS, FILED)
    with patch.object(settings, "SCRAPER_ENABLED", True), patch.object(settings, "SCRAPER_SEC_EDGAR_ENABLED", True), \
         patch.object(sec_client, "_get_text", side_effect=e.text), \
         patch.object(sec_client, "_submissions", side_effect=e.record), \
         patch.object(sec_13dg, "_issuer_counts", return_value=None), \
         patch.object(sec_13dg, "_rights_changes", return_value=None), \
         patch.object(sec_lookup, "_exact_name_registrant", return_value=None), \
         patch("app.scraper.sec_names.lists_exactly", return_value=None):
        yield e


def _newest(it_db, edgar, acc=DEC, form="SCHEDULE 13D/A", day="2026-12-22"):
    """What a scrape writes: the newest statement, whole."""
    if not it_db.run_command("MATCH (e:Entity {id: $i}) RETURN e.id AS id", {"i": VAIL}):
        it_db.run_command("CREATE (:Entity {id: $i, name: $n, name_normalized: 'vail resorts', type: 'company', sec_cik: $c})",
                          {"i": VAIL, "n": ISSUER_NAME, "c": ISSUER})
    [found] = sec_13dg.read_group_statements(ISSUER_NAME, ISSUER, [
        {"form_type": form, "file_date": day, "accession": acc, "index_url": f"https://x.test/{acc}-index.htm"}])
    ownership_filings._write_ownership_filings(VAIL, ISSUER_NAME, [found], SID, [])
    edgar.asked.clear()


def _history(edgar, **kw):
    return group_history.write_group_history(VAIL, ISSUER_NAME, ISSUER, SID, edgar.record(ISSUER), **kw)


def _lines(it_db):
    """party → (since, until, since_basis), over every group"""
    rows = it_db.run_command("MATCH (m)-[r:MEMBER_OF]->(:VotingGroup) RETURN coalesce(m.name, m.full_name) AS n, "
                             "r.since AS a, r.until AS b, r.since_basis AS c")
    assert len({r["n"] for r in rows}) == len(rows), rows
    return {r["n"]: (r["a"], r["b"], r["c"]) for r in rows}


def _group(it_db):
    [g] = it_db.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity) RETURN g.name AS name, g.member_keys AS roster, "
                            "r.source_date AS day, r.source_url AS url, r.bloc_percent AS bloc, r.until AS until")
    return g


def test_who_left_the_group_and_when(it_db, edgar):
    _newest(it_db, edgar)
    before = _group(it_db)
    assert set(_lines(it_db)) == {"Oasis Management Co Ltd.", "Seth Fischer"}
    assert _history(edgar) == {"groups": 1, "read": 2, "written": 2, "schedules": 0, "lost": 0}
    first, all_along = "2026-09-29", ("2026-09-29", None, "oldest_statement")
    assert _lines(it_db) == {
        "Oasis Management Co Ltd.": all_along, "Seth Fischer": all_along,
        "M. Ashton Hudson": (first, "2026-12-22", "oldest_statement"),
        "Robert Chapek": (first, "2026-12-22", "oldest_statement"),
        "Bryce Roberts": (first, "2026-11-03", "oldest_statement"),
        "Picabo Street": (first, "2026-11-03", "oldest_statement")}
    assert _group(it_db) == before                                # the roster, the name and the holding stay December's
    assert it_db.run_command("MATCH (p:Person)-[:OWNS]->() RETURN count(p) AS n") == [{"n": 0}]
    assert DEC not in edgar.asked                                 # the statement the group carries is not read again


def test_an_older_statement_whose_filer_reports_nothing_itself_is_no_exit(it_db, edgar):
    """Findings item 376: who files for a group may hold nothing (GAMCO Investors for the Gabelli companies);
    the statement still says who was a party of it on its day."""
    edgar.docs[NOV] = schedule("0001582090", party("Oasis Management Co Ltd.", "0001582090", "OO", shares=0, pct=0), FISCHER, HUDSON, CHAPEK)
    _newest(it_db, edgar)
    assert _history(edgar) == {"groups": 1, "read": 2, "written": 2, "schedules": 0, "lost": 0}
    assert _lines(it_db)["Bryce Roberts"][1] == "2026-11-03"          # by November's roster


def test_a_party_that_joined_later_has_a_stated_start(it_db, edgar):
    edgar.docs[NOV] = schedule("0001582090", OASIS, FISCHER)
    edgar.docs[SEP] = schedule("0001582090", OASIS, HUDSON, FISCHER)
    edgar.docs[DEC] = schedule("0001582090", OASIS, FISCHER, CHAPEK)
    _newest(it_db, edgar)
    _history(edgar)
    assert _lines(it_db)["Robert Chapek"] == ("2026-12-22", None, "newly_listed")
    assert _lines(it_db)["M. Ashton Hudson"] == ("2026-09-29", "2026-11-03", "oldest_statement")


def test_a_list_is_read_once_and_then_only_what_is_new(it_db, edgar):
    _newest(it_db, edgar)
    _history(edgar)
    assert it_db.run_command("MATCH (e:Entity {id: $i}) RETURN e.group_statements_read_until AS d", {"i": VAIL}) == [
        {"d": "2026-12-22"}]
    edgar.asked.clear()
    assert _history(edgar) == {"groups": 1, "read": 0, "written": 0, "schedules": 0, "lost": 0} and edgar.asked == []
    lines = _lines(it_db)
    assert _history(edgar, anew=True)["written"] == 2 and _lines(it_db) == lines        # … and again changes nothing


def test_a_lost_statement_is_asked_for_again(it_db, edgar):
    _newest(it_db, edgar)
    edgar.lost = {SEP}
    got = _history(edgar)
    assert got["written"] == 1 and got["lost"] >= 1 and "Picabo Street" not in _lines(it_db)
    edgar.lost = set()
    assert _history(edgar)["written"] == 2
    assert _lines(it_db)["Picabo Street"][:2] == ("2026-09-29", "2026-11-03")


def test_a_statement_no_scrape_has_taken_yet_is_waited_for(it_db, edgar):
    """The group carries September's; November's and December's came since. The
    pass writes neither as history and does not count them as read: the next
    scrape takes December's, and November's is this pass's again."""
    _newest(it_db, edgar, SEP, "SCHEDULE 13D", "2026-09-29")
    edgar.docs[NOV] = schedule("0001582090", OASIS, FISCHER, HUDSON, party("Nora Newcomer"))
    assert _history(edgar)["written"] == 0
    assert "Nora Newcomer" not in _lines(it_db) and len(_lines(it_db)) == 6
    _newest(it_db, edgar)
    assert _history(edgar)["written"] >= 1
    assert _lines(it_db)["Nora Newcomer"] == ("2026-11-03", "2026-12-22", "newly_listed")


def test_a_statement_is_told_by_the_one_after_it_not_by_the_newest_alone(it_db, edgar):
    """EchoStar: the family's trusts change every few months. September's names
    two parties December's does — too few of its own — and all of November's."""
    a, b, c, d = (party(f"Ergen Two-Year {m} GRAT", None, "OO") for m in ("May 2023", "June 2023", "May 2024", "June 2024"))
    e, f = (party(f"Ergen Two-Year {m} GRAT", None, "OO") for m in ("May 2025", "June 2025"))
    edgar.docs = {DEC: schedule("0001582090", OASIS, c, d, e, f), NOV: schedule("0001582090", OASIS, a, b, c, d),
                  SEP: schedule("0001582090", OASIS, a, b, party("Cantey Ergen"))}
    _newest(it_db, edgar)
    assert _history(edgar)["written"] == 2
    lines = _lines(it_db)
    assert lines["Cantey Ergen"][:2] == ("2026-09-29", "2026-11-03")
    assert lines["Ergen Two-Year May 2023 GRAT"][:2] == ("2026-09-29", "2026-12-22")


def test_a_statement_the_groups_own_says_it_continues_is_its_older_one(it_db, edgar):
    """Bio-Rad: the lead filer died and one party is shared — no roster match, but
    the amendment names the day."""
    note = "This Amendment No. 9 amends the Schedule 13D filed on September 29, 2026, as amended."
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, note=note),
                  SEP: schedule("0001248076", party("Alice N. Schwartz", "0001248076"), FISCHER)}
    edgar.filed = [FILED[0], FILED[2]]
    _newest(it_db, edgar)
    assert _history(edgar)["written"] == 1
    assert _lines(it_db)["Alice N. Schwartz"] == ("2026-09-29", "2026-12-22", "oldest_statement")


SIX = "0001104659-26-000010"


def _mid_penn(it_db, edgar, *left_out):
    """Mid Penn Bancorp: Susan D. Hudson filed No. 1 to No. 5 with Philip A. Norcross, he No. 6 to No. 8 with a company
    of his own. Each names the original schedule's day and none of the others' (findings item 383)."""
    hudson, he, his = party("Susan D. Hudson", "0002044313"), party("Philip A. Norcross"), party("GAH Capital, LLC", None, "OO")
    capital, trust = party("General American Capital, LLC", None, "OO"), party("Indiana Pacific General Trust", None, "OO")
    note = "This Amendment No. {} amends the statement on Schedule 13D filed on November 8, 2024."
    edgar.docs = {DEC: schedule("0001548007", party("Philip A. Norcross", "0001548007"), his, note=note.format(8), number=8),
                  SIX: schedule("0001548007", party("Philip A. Norcross", "0001548007"), his, note=note.format(6), number=6),
                  NOV: schedule("0002044313", hudson, capital, trust, he, note=note.format(5), number=5),
                  SEP: schedule("0002044313", hudson, capital, party("Nora Before"), note=note.format(1), number=1)}
    edgar.filed = [row for row in (FILED[0], ("SCHEDULE 13D/A", "2026-12-01", SIX), FILED[1], ("SCHEDULE 13D/A", "2026-09-29", SEP))
                   if row[2] not in left_out]
    _newest(it_db, edgar)


def test_the_number_the_group_carries_tells_the_one_before_it_changed_hands(it_db, edgar):
    _mid_penn(it_db, edgar, SIX, SEP)                     # his first statement here is the one the group has
    assert _history(edgar) == {"groups": 1, "read": 1, "written": 1, "schedules": 0, "lost": 0}
    assert _lines(it_db)["Susan D. Hudson"] == ("2026-11-03", "2026-12-22", "oldest_statement")


def test_the_statements_before_the_schedule_changed_hands_are_its_older_ones(it_db, edgar):
    _mid_penn(it_db, edgar)
    before = _group(it_db)
    assert _history(edgar) == {"groups": 1, "read": 3, "written": 3, "schedules": 0, "lost": 0}
    first = "2026-09-29"
    assert _lines(it_db) == {
        "Philip A. Norcross": ("2026-11-03", None, "newly_listed"), "GAH Capital, LLC": ("2026-12-01", None, "newly_listed"),
        "Susan D. Hudson": (first, "2026-12-01", "oldest_statement"), "General American Capital, LLC": (first, "2026-12-01", "oldest_statement"),
        "Indiana Pacific General Trust": ("2026-11-03", "2026-12-01", "newly_listed"),
        "Nora Before": (first, "2026-11-03", "oldest_statement")}                    # No. 1 is known by No. 5 alone
    assert _group(it_db) == before


def test_another_groups_statement_is_not_this_ones(it_db, edgar):
    """Redwire's Bain Capital group left the company: nothing here carries it, so
    its old statements write no party, no second group and no holding."""
    edgar.docs[NOV] = schedule("0001999999", party("Bain Capital Credit Member, LLC", "0001999999", "OO"), party("BCC Aggregator, L.P.", None, "PN"))
    edgar.docs[SEP] = schedule("0001582091", FISCHER, party("Somebody Else"))        # one shared party alone is no proof
    _newest(it_db, edgar)
    assert _history(edgar) == {"groups": 1, "read": 2, "written": 0, "schedules": 0, "lost": 0}
    assert set(_lines(it_db)) == {"Oasis Management Co Ltd.", "Seth Fischer"}
    assert it_db.run_command("MATCH (:VotingGroup) RETURN count(*) AS n") == [{"n": 1}]


NORMAN, TRUST = party("Norman D. Schwartz", "0000940805"), party("Alice N. Schwartz Revocable Trust", None, "OO")
RAVEN, STEVEN, ALICE = party("Blue Raven Partners, L.P.", None, "PN"), party("Steven D. Schwartz"), party("Alice N. Schwartz")
NORMAN_B = party("Norman D. Schwartz", "0000940805", "IN", 100, 97.2)
CLASS_A, CLASS_B, FIRST = "Class A Common Stock", "Class B Common Stock", "0001104659-26-000008"
BIO_RAD = {DEC: schedule("0000940805", NORMAN, TRUST, title=CLASS_A),
           NOV: schedule("0000940805", NORMAN_B, STEVEN, RAVEN, TRUST, title=CLASS_B),
           SEP: schedule("0000940805", NORMAN, TRUST, ALICE, title=CLASS_A),
           FIRST: schedule("0000940805", NORMAN, TRUST, party("Nora Before"), title="Common Stock")}


def _groups(it_db):
    """share class → (the day of the statement, until, party → (since, until))"""
    rows = it_db.run_command("MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup)-[o:OWNS]->(:Entity) RETURN o.share_class AS cls, o.source_date AS day, "
                             "o.until AS until, coalesce(m.name, m.full_name) AS n, r.since AS a, r.until AS b")
    return {cls: ({(r["day"], r["until"]) for r in rows if r["cls"] == cls}.pop(),
                  {r["n"]: (r["a"], r["b"]) for r in rows if r["cls"] == cls}) for cls in {r["cls"] for r in rows}}


def test_the_familys_schedule_about_the_other_class_is_a_group_of_its_own(it_db, edgar):
    """Bio-Rad's family files one schedule for Class A and one for Class B, under
    one number. Blue Raven Partners and Steven D. Schwartz are parties of Class
    B's alone, and stood as having left Class A's (findings item 357); Class
    B's itself, 97.2 % of that class, was nowhere: a scrape reads a filer's
    newest statement, which is Class A's (item 358)."""
    edgar.docs, edgar.filed = dict(BIO_RAD), [*FILED, ("SCHEDULE 13D", "2026-08-03", FIRST)]
    _newest(it_db, edgar)
    before = _group(it_db)
    assert _history(edgar) == {"groups": 1, "read": 3, "written": 2, "schedules": 1, "lost": 0}
    assert _groups(it_db) == {
        CLASS_A: (("2026-12-22", None), {
            "Norman D. Schwartz": ("2026-08-03", None), "Alice N. Schwartz Revocable Trust": ("2026-08-03", None),
            "Alice N. Schwartz": ("2026-09-29", "2026-12-22"),                         # Class A's own older statement
            "Nora Before": ("2026-08-03", "2026-09-29")}),                             # a title without a letter
        CLASS_B: (("2026-11-03", None), {n: ("2026-11-03", None) for n in (
            "Norman D. Schwartz", "Steven D. Schwartz", "Blue Raven Partners, L.P.", "Alice N. Schwartz Revocable Trust")})}
    [a] = it_db.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity) WHERE r.share_class = $c RETURN g.name AS name, g.member_keys AS roster, "
                            "r.source_date AS day, r.source_url AS url, r.bloc_percent AS bloc, r.until AS until", {"c": CLASS_A})
    assert a == before                                                                 # Class A's stays as it was
    [b] = it_db.run_command("MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity) WHERE r.share_class = $c RETURN g.name AS name, r.bloc_percent AS bloc, "
                            "r.source_url AS url", {"c": CLASS_B})
    assert (b["name"], b["bloc"]) == ("Joint filing · Norman D. Schwartz and 3 affiliates", 97.2) and NOV.replace("-", "") in b["url"]
    # the two in both schedules are one node each
    assert it_db.run_command("MATCH (n) WHERE coalesce(n.name, n.full_name) IN ['Norman D. Schwartz', 'Alice N. Schwartz Revocable Trust'] "
                             "RETURN count(n) AS n") == [{"n": 2}]
    # … and a second reading adds nothing
    lines = _groups(it_db)
    assert _history(edgar, anew=True)["schedules"] == 0 and _groups(it_db) == lines


def test_the_other_schedules_older_statement_gives_it_the_members_it_had(it_db, edgar):
    edgar.docs = {DEC: BIO_RAD[DEC], NOV: BIO_RAD[NOV], SEP: BIO_RAD[SEP],
                  FIRST: schedule("0000940805", NORMAN, STEVEN, RAVEN, ALICE, title=CLASS_B)}
    edgar.filed = [*FILED, ("SCHEDULE 13D", "2026-08-03", FIRST)]
    _newest(it_db, edgar)
    assert _history(edgar) == {"groups": 1, "read": 3, "written": 2, "schedules": 1, "lost": 0}
    assert _groups(it_db)[CLASS_B][1] == {
        "Norman D. Schwartz": ("2026-08-03", None), "Steven D. Schwartz": ("2026-08-03", None),
        "Blue Raven Partners, L.P.": ("2026-08-03", None), "Alice N. Schwartz": ("2026-08-03", "2026-11-03"),
        "Alice N. Schwartz Revocable Trust": ("2026-11-03", None)}


def _gone(title):
    return schedule("0000940805", *(party(n, c, k, 0, 0) for n, c, k in (
        ("Norman D. Schwartz", "0000940805", "IN"), ("Steven D. Schwartz", None, "IN"), ("Blue Raven Partners, L.P.", None, "PN"),
        ("Alice N. Schwartz Revocable Trust", None, "OO"))), title=title)


@pytest.mark.parametrize("scraped", [True, False], ids=["its group is here", "no group of it yet"])
def test_the_other_schedules_exit_ends_its_holding(it_db, edgar, scraped):
    """The family turns its Class B into Class A and files both amendments on one
    day: the scrape reads the one about Class A."""
    exit_ = "0001104659-26-000010"
    edgar.docs = {DEC: BIO_RAD[DEC], exit_: _gone(CLASS_B), NOV: BIO_RAD[NOV], SEP: BIO_RAD[SEP]}
    edgar.filed = [FILED[0], ("SCHEDULE 13D/A", "2026-12-22", exit_), *FILED[1:]]
    if scraped:
        _newest(it_db, edgar, acc=NOV, day="2026-11-03")
        it_db.run_command("MATCH (e:Entity {id: $i}) SET e.group_statements_read_until = '2026-11-03'", {"i": VAIL})
    _newest(it_db, edgar)
    assert _history(edgar)["schedules"] == 1
    groups = _groups(it_db)
    assert groups[CLASS_B][0] == ("2026-11-03", "2026-12-01") and groups[CLASS_A][0] == ("2026-12-22", None)    # the cover's date of event
    assert it_db.run_command("MATCH (:VotingGroup)-[r:OWNS]->() RETURN count(r) AS n") == [{"n": 2}]


def test_an_exit_from_the_class_we_have_is_no_schedule(it_db, edgar):
    """An older exit, before the parties came back, ends nothing."""
    edgar.docs = {DEC: BIO_RAD[DEC], NOV: _gone(CLASS_A), SEP: BIO_RAD[SEP]}
    _newest(it_db, edgar)
    assert _history(edgar) == {"groups": 1, "read": 2, "written": 1, "schedules": 0, "lost": 0}
    assert set(_groups(it_db)) == {CLASS_A} and _groups(it_db)[CLASS_A][0] == ("2026-12-22", None)


def test_the_first_schedules_older_statements_are_still_told_after_the_other_is_written(it_db, edgar):
    """Class A's of August shares two parties with the one of November and one with today's; the
    one of July is named by the one of November. Class B's is read between them."""
    nov_a, july, hudson = "0001104659-26-000020", "0001104659-26-000007", party("M. Ashton Hudson", "0000940806")
    edgar.docs = {DEC: BIO_RAD[DEC], nov_a: schedule("0000940805", NORMAN, TRUST, ALICE, HUDSON, title=CLASS_A,
                                                     note="This Amendment amends the Schedule 13D filed on July 18, 2026, as amended."),
                  NOV: schedule("0000940805", NORMAN_B, STEVEN, ALICE, HUDSON, title=CLASS_B),
                  FIRST: schedule("0000940806", hudson, ALICE, CHAPEK, title=CLASS_A),
                  july: schedule("0000940807", party("Picabo Street", "0000940807"), hudson, title=CLASS_A)}
    edgar.filed = [FILED[0], ("SCHEDULE 13D/A", "2026-11-20", nov_a), FILED[1], ("SCHEDULE 13D/A", "2026-08-03", FIRST),
                   ("SCHEDULE 13D", "2026-07-18", july)]
    _newest(it_db, edgar)
    assert _history(edgar) == {"groups": 1, "read": 4, "written": 3, "schedules": 1, "lost": 0}
    lines = _groups(it_db)[CLASS_A][1]
    assert lines["Robert Chapek"] == ("2026-08-03", "2026-11-20") and lines["Picabo Street"] == ("2026-07-18", "2026-08-03")


def test_an_earlier_title_of_the_same_schedule_is_no_second_holding(it_db, edgar):
    """Nothing about Class A is as old as the statement about Class B: a merger gave the shares another letter."""
    edgar.docs = {DEC: BIO_RAD[DEC], NOV: BIO_RAD[NOV]}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    assert _history(edgar)["schedules"] == 0 and set(_groups(it_db)) == {CLASS_A}


def test_a_lost_statement_of_the_other_schedule_is_read_the_next_time(it_db, edgar):
    edgar.docs, edgar.filed = {k: BIO_RAD[k] for k in (DEC, NOV, SEP)}, FILED
    _newest(it_db, edgar)
    edgar.lost.add(NOV)
    assert _history(edgar)["schedules"] == 0 and set(_groups(it_db)) == {CLASS_A}
    edgar.lost.clear()
    assert _history(edgar)["schedules"] == 1 and set(_groups(it_db)) == {CLASS_A, CLASS_B}


@pytest.mark.parametrize("order", [(NOV, DEC), (DEC, NOV)], ids=["class B first", "class A first"])
def test_a_scrape_that_meets_both_schedules_keeps_both(it_db, edgar, order):
    """Under two numbers, both are their filers' newest statements."""
    edgar.docs = dict(BIO_RAD)
    for acc in order:
        _newest(it_db, edgar, acc=acc, day={DEC: "2026-12-22", NOV: "2026-11-03"}[acc])
    assert {cls: (day, len(members)) for cls, (day, members) in _groups(it_db).items()} == {
        CLASS_A: (("2026-12-22", None), 2), CLASS_B: (("2026-11-03", None), 4)}


@pytest.mark.parametrize("older, newer", [
    (party("Mr. Raymond Debbane"), party("Raymond Debbane")),                                      # Lexicon
    (party("Stier Jennifer", "0001965637"), party("Jennifer Stier")),                              # ZoomInfo
    (party("The Mark and Robyn Jones Descendants Trust 2014", None, "OO"),
     party("The Mark & Robyn Jones Descendants Trust 2014", None, "OO")),                          # Goosehead
    (party("Affinity Partners???Fund I Co-Invest???GP", None, "OO"),
     party("Affinity Partners Fund I Co-Invest GP", None, "OO")),                                  # QXO
    (party("SB Northstar LP", "0001818296", "PN"), party("SB Northstar LP", "0001972882", "PN")),  # SoftBank, Symbotic
    (party("Jones Alexander B"), party("Alexander B. Jones")),
    (party("FREDERICK W. MOHN"), party("Frederik W. Mohn", "0001729638")),                         # Transocean (item 366)
    (party("Vavilovs Valerjis"), party("Valerijs Vavilovs")),                                      # Cipher Digital
], ids=["Mr.", "surname first", "and", "punctuation", "another number", "surname first, no number", "a letter more",
        "two letters swapped"])
def test_one_party_spelled_two_ways_did_not_leave(it_db, edgar, older, newer):
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, newer), NOV: schedule("0001582090", OASIS, FISCHER, older)}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    names = set(_lines(it_db))
    assert _history(edgar)["written"] == 1
    lines = _lines(it_db)
    assert set(lines) == names and len(names) == 3
    assert all(line == ("2026-11-03", None, "oldest_statement") for line in lines.values())


@pytest.mark.parametrize("older, newer, shown, number", [
    (("Mr. Raymond Debbane", None, "IN"), ("Raymond Debbane", None, "IN"), "Raymond Debbane", None),
    (("Raymond J. Debbane", None, "IN"), ("Raymond Debbane", None, "IN"), "Raymond Debbane", None),                    # Lexicon
    (("Stier Jennifer", "0001965637", "IN"), ("Jennifer Stier", None, "IN"), "Jennifer Stier", "0001965637"),          # ZoomInfo
    (("Jennifer Stier", None, "IN"), ("Stier Jennifer A", "0001965637", "IN"), "Stier Jennifer A", "0001965637"),       # … learns it
    (("FREDERICK W. MOHN", None, "IN"), ("Frederik W. Mohn", "0001729638", "IN"), "Frederik W. Mohn", "0001729638"),   # Transocean
    (("FREDERICK W. MOHN", "0001729638", "IN"), ("Frederik W. Mohn", "0001729638", "IN"), "Frederik W. Mohn", "0001729638"),
    (("The Mark and Robyn Jones Descendants Trust 2014", None, "OO"), ("The Mark & Robyn Jones Descendants Trust 2014", None, "OO"),
     "The Mark and Robyn Jones Descendants Trust 2014", None),                                                         # a company's name stays
    (("Affinity Partners???Fund I Co-Invest???GP", None, "OO"), ("Affinity Partners Fund I Co-Invest GP", "0001999001", "OO"),
     "Affinity Partners???Fund I Co-Invest???GP", "0001999001"),
])
def test_the_newer_statement_meets_the_groups_party_too(it_db, edgar, older, newer, shown, number):
    """A graph that is kept up reads the statements in the order they are filed: whom the older one
    named is the newer one's party under another spelling, and never left (findings item 349)."""
    edgar.docs = {NOV: schedule("0001582090", OASIS, FISCHER, party(*older)), DEC: schedule("0001582090", OASIS, FISCHER, party(*newer))}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar, acc=NOV, day="2026-11-03")
    assert len(_lines(it_db)) == 3
    _newest(it_db, edgar)
    lines = _lines(it_db)
    assert len(lines) == 3 and all(line[1] is None for line in lines.values()) and shown in lines
    [node] = it_db.run_command("MATCH (m)-[:MEMBER_OF]->(:VotingGroup) WHERE coalesce(m.name, m.full_name) = $n RETURN m.sec_cik AS c", {"n": shown})
    assert node["c"] == number


@pytest.mark.parametrize("number", [None, "0001410600"])
@pytest.mark.parametrize("older, newer, shown", [("Peter A. Feld", "Peter A Feld", "Peter A. Feld"), ("Peter A Feld", "Peter A. Feld", "Peter A. Feld"),
                                                 ("John Fichthorn", "JOHN FICHTHORN", "John Fichthorn")])
def test_the_same_letters_are_no_news_of_a_name(it_db, edgar, older, newer, shown, number):
    edgar.docs = {NOV: schedule("0001582090", OASIS, FISCHER, party(older, number)), DEC: schedule("0001582090", OASIS, FISCHER, party(newer, number))}
    _newest(it_db, edgar, acc=NOV, day="2026-11-03")
    _newest(it_db, edgar)
    lines = _lines(it_db)
    assert len(lines) == 3 and shown in lines and not any(line[1] for line in lines.values())


@pytest.mark.parametrize("filer", [True, False], ids=["the filer", "a member"])
@pytest.mark.parametrize("name, codes, kind", [("Cynda Beauchamp", ("IN", "OO"), "Person"),              # NET Power, a week apart
                                               ("Virtuous Industries Holding", ("OO", "IN"), "Entity")])
def test_a_party_typed_as_the_other_kind_is_the_one_the_group_has_met(it_db, edgar, name, codes, kind, filer):
    """Another code of Item 8 in the next statement is a slip, not another party."""
    def parties(code):
        return [party(name, "0001582092" if filer else None, code), OASIS, FISCHER][::1 if filer else -1]

    lead = "0001582092" if filer else "0001582090"
    edgar.docs = {NOV: schedule(lead, *parties(codes[0])), DEC: schedule(lead, *parties(codes[1]))}
    _newest(it_db, edgar, acc=NOV, day="2026-11-03")
    _newest(it_db, edgar)
    lines = _lines(it_db)
    assert len(lines) == 3 and not any(line[1] for line in lines.values())
    assert it_db.run_command(f"MATCH (m:{kind})-[:MEMBER_OF]->(:VotingGroup) WHERE coalesce(m.name, m.full_name) = $n RETURN count(m) AS n", {"n": name}) == [{"n": 1}]


@pytest.mark.parametrize("lead", [True, False], ids=["the filer", "a party"])
def test_the_filer_of_the_newer_statement_is_met_too(it_db, edgar, lead):
    """Seth Fischer was a party without a number; now he files, with one, spelt otherwise."""
    him = party("Fischer Seth H", "0001582091")
    edgar.docs = {NOV: schedule("0001582090", OASIS, party("Seth Fischer"), CHAPEK), DEC: schedule("0001582091" if lead else "0001582090", him, OASIS, CHAPEK)}
    _newest(it_db, edgar, acc=NOV, day="2026-11-03")
    _newest(it_db, edgar)
    lines = _lines(it_db)
    assert len(lines) == 3 and not any(line[1] for line in lines.values())
    assert it_db.run_command("MATCH (p:Person {sec_cik: '0001582091'}) RETURN count(p) AS n") == [{"n": 1}]


def test_a_company_that_files_now_is_met_as_the_party_it_was(it_db, edgar):
    edgar.docs = {NOV: schedule("0001582090", OASIS, FISCHER, party("Affinity Partners???Fund I Co-Invest???GP", None, "OO")),
                  DEC: schedule("0001999001", party("Affinity Partners Fund I Co-Invest GP", "0001999001", "OO"), OASIS, FISCHER)}
    _newest(it_db, edgar, acc=NOV, day="2026-11-03")
    _newest(it_db, edgar)
    assert len(_lines(it_db)) == 3 and not any(line[1] for line in _lines(it_db).values())
    assert it_db.run_command("MATCH (e:Entity {sec_cik: '0001999001'}) RETURN count(e) AS n") == [{"n": 1}]


@pytest.mark.parametrize("older, newer", [
    (("Kristin Mohn", "0001999001", "IN"), ("Kristen Mohn", "0001999002", "IN")),                  # two numbers are two people
    (("Jones Alexander B", "0001999001", "IN"), ("Alexander B. Jones", "0001999002", "IN")),       # … under one name, too
    (("Harris Foundation", None, "IN"), ("Harris Foundation, Inc.", None, "OO")),                  # no person is an Inc.
    (("Christine Mohn", None, "IN"), ("Christina Mohn", None, "IN")),
    (("SB Northstar LP", "0001818296", "PN"), ("SB Northstar LP", "0001972882", "PN")),            # and two companies
])
def test_whom_the_newer_statement_does_not_name_has_left(it_db, edgar, older, newer):
    edgar.docs = {NOV: schedule("0001582090", OASIS, FISCHER, party(*older)), DEC: schedule("0001582090", OASIS, FISCHER, party(*newer))}
    _newest(it_db, edgar, acc=NOV, day="2026-11-03")
    _newest(it_db, edgar)
    rows = it_db.run_command("MATCH (m)-[r:MEMBER_OF]->(:VotingGroup) RETURN m.id AS id, r.until AS b")
    assert len(rows) == 4 and [r["b"] for r in rows if r["b"]] == ["2026-12-22"]


@pytest.mark.parametrize("filer", ["0000918186", "0001582090"], ids=["the filer's block", "a member's"])
@pytest.mark.parametrize("first", [True, False], ids=["a new party", "a known one"])
def test_the_newest_statements_wrong_number_makes_no_company_of_a_person(it_db, edgar, first, filer):
    """W. R. Berkley's 13D/A of 2025-12-11, read while it was the newest: the father's number stands on the LLC."""
    him, llc = party("William R. Berkley", "0000918186"), party("WR Berkley & Others LLC", None, "HC")
    edgar.docs = {NOV: schedule("0000918186", him, FISCHER, OASIS, *([] if first else [llc])),
                  DEC: schedule(filer, party("WR Berkley & Others LLC", "0000918186", "HC"), FISCHER, OASIS, party("William R. Berkley"))}
    _newest(it_db, edgar, acc=NOV, day="2026-11-03")
    _newest(it_db, edgar)
    assert it_db.run_command("MATCH (p:Person {sec_cik: '0000918186'}) RETURN p.full_name AS n") == [{"n": "William R. Berkley"}]
    assert it_db.run_command("MATCH (e:Entity) WHERE e.name = 'WR Berkley & Others LLC' RETURN e.sec_cik AS c") == [{"c": None}]
    lines = _lines(it_db)
    assert len(lines) == 4 and not any(line[1] for line in lines.values())


@pytest.mark.parametrize("left, there", [
    ([("Christine Mohn", None)], ("Christina Mohn", None)),                                        # two sisters
    ([("Kristin Mohn", "0001999001")], ("Kristen Mohn", "0001999002")),                            # two numbers
    ([("Frederick A. Mohn", None)], ("Frederik W. Mohn", None)),                                   # two initials
    ([("Frederick Mohn", None), ("Frederik Mohn", None)], ("Frederik Mohn", None)),                # both on the older cover
], ids=["the last letter", "two numbers", "two initials", "named beside"])
def test_a_letter_is_not_always_a_slip(it_db, edgar, left, there):
    """A family files together: whoever could be somebody else is, and has left."""
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, party(*there)),
                  NOV: schedule("0001582090", OASIS, FISCHER, *(party(*p) for p in left))}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    _history(edgar)
    lines = _lines(it_db)
    assert len(lines) == 4 and [n for n, line in lines.items() if line[1]] == [left[0][0]]


def test_a_party_stands_under_its_name_alone(it_db, edgar):
    """The schedule's own shorthand and a doctor's title are no part of it; a name the company had before is kept as
    such (findings item 354). Names of América Móvil's and Sofinnova's schedules."""
    carso = ('Control Empresarial de Capitales S.A. de C.V, formerly known as Inversora Carso, S.A. de C.V. '
             '("Control Empresarial")')
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, party('Dr. James I. Healy ("Healy")'), party(carso, None, "CO")),
                  NOV: schedule("0001582090", OASIS, FISCHER, party("Healy James I"), party('GFI Holdings LLC (“GFI”) f/k/a GF Old LLC', None, "OO"))}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    assert _history(edgar)["written"] == 1
    lines = _lines(it_db)
    assert {n: bool(line[1]) for n, line in lines.items()} == {
        "Oasis Management Co Ltd.": False, "Seth Fischer": False, "James I. Healy": False,
        "Control Empresarial de Capitales S.A. de C.V": False, "GFI Holdings LLC": True}
    former = {r["n"]: r["f"] for r in it_db.run_command("MATCH (e:Entity) WHERE e.former_names IS NOT NULL RETURN e.name AS n, e.former_names AS f")}
    assert {n: [f.split("|")[0] for f in fs] for n, fs in former.items() if fs} == {
        "Control Empresarial de Capitales S.A. de C.V": ["Inversora Carso, S.A. de C.V."], "GFI Holdings LLC": ["GF Old LLC"]}


MANAGER = ("Philip A. Norcross, individually and in his capacity as Manager and Trustee", "Susan D. Hudson, in her capacity as Manager and a Trustee")
ASSISTANT = "Philip A. Norcross, individually and in his capacity as Assistant Manager and Trustee"
DOLBY = "Dagmar Dolby, as Trustee of the Ray Dolby 2002 Trust A dated April 19, 2002"


@pytest.mark.parametrize("order", [(DEC, NOV), (NOV, DEC)])
def test_a_person_is_one_whatever_they_sign_as(it_db, edgar, order):
    """Mid Penn Bancorp, 2026: Susan D. Hudson files with Philip A. Norcross, then he does, each naming the capacity they
    sign in. All three names were companies on dev, him twice (findings item 380). A trust its trustee's name stands
    for, Dolby Laboratories', stays a party of its own."""
    edgar.docs = {DEC: schedule("0001548007", party(MANAGER[0], "0001548007"), party("GAH Capital, LLC", None, "OO")),
                  NOV: schedule("0002044313", party(MANAGER[1], "0002044313"), party("General American Capital, LLC", None, "OO"),
                                party(ASSISTANT), party(DOLBY, "0001316241", "OO"))}
    for acc in order:
        _newest(it_db, edgar, acc, day="2026-12-22" if acc == DEC else "2026-11-03")
    assert sorted((r["n"], r["c"]) for r in it_db.run_command("MATCH (p:Person) RETURN p.full_name AS n, p.sec_cik AS c")) == [
        ("Philip A. Norcross", "0001548007"), ("Susan D. Hudson", "0002044313")]
    assert sorted(r["n"] for r in it_db.run_command("MATCH (:VotingGroup)<-[:MEMBER_OF]-(e:Entity) RETURN e.name AS n")) == [
        DOLBY, "GAH Capital, LLC", "General American Capital, LLC"]
    assert sorted(r["n"] for r in it_db.run_command("MATCH (g:VotingGroup) RETURN g.name AS n")) == [
        "Joint filing · Philip A. Norcross and 1 affiliate", "Joint filing · Susan D. Hudson and 3 affiliates"]


def test_a_registers_name_on_the_node_does_not_hide_the_party(it_db, edgar):
    """EDGAR calls the number the newest statement gives SB Northstar GP; the
    statements call the party SB Northstar LP, both of them."""
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, party("SB Northstar LP", "0001972882", "PN")),
                  NOV: schedule("0001582090", OASIS, FISCHER, party("SB Northstar LP", "0001818296", "PN"))}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    it_db.run_command("MATCH (e:Entity {sec_cik: '0001972882'}) SET e.name = 'SB Northstar GP', e.aliases = []")
    _history(edgar)
    assert _lines(it_db)["SB Northstar GP"] == ("2026-11-03", None, "oldest_statement") and len(_lines(it_db)) == 3


def test_a_spelling_one_statement_gives_with_the_number_counts_in_the_next(it_db, edgar):
    """Redwire: Michael Robert Greene, "Green" with his number in June 2025 and
    "Green" without one in January."""
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, party("Michael Robert Greene", "0001881294")),
                  NOV: schedule("0001582090", OASIS, FISCHER, party("Michael Robert Green", "0001881294")),
                  SEP: schedule("0001582090", OASIS, FISCHER, party("Michael Robert Green"))}
    _newest(it_db, edgar)
    assert _history(edgar)["written"] == 2
    lines = _lines(it_db)
    assert len(lines) == 3 and lines["Michael Robert Greene"] == ("2026-09-29", None, "oldest_statement")


def test_a_company_with_a_mans_number_is_not_the_man(it_db, edgar):
    """… also where the statement does not name him beside it."""
    him, llc = party("William R. Berkley", "0000918186"), party("WR Berkley & Others LLC", "0000918186", "HC")
    edgar.docs = {DEC: schedule("0000918186", him, FISCHER, OASIS), NOV: schedule("0000918186", llc, FISCHER, OASIS)}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    _history(edgar)
    lines = _lines(it_db)
    assert lines["William R. Berkley"] == ("2026-12-22", None, "newly_listed")
    assert lines["WR Berkley & Others LLC"] == ("2026-11-03", "2026-12-22", "oldest_statement")


@pytest.mark.parametrize("record, older, signed", [
    ("Altman Samuel H", "Altman Samuel H", "s/ Samuel H. Altman"),
    ("Vavilovs Valerijs", "Vavilovs Valerjis", "/s/ Valerjis Vavilovs")])          # Cipher Digital, 2026-10-07
def test_an_old_statement_renames_nobody(it_db, edgar, record, older, signed):
    """Its signature may spell a member in another way; the document's spelling
    outranks the record's wherever a name is chosen (item 238), but not here."""
    signature = (f"<signatureInfo><signaturePerson><signatureReportingPerson>{older}</signatureReportingPerson>"
                 f"<signatureDetails><signature>{signed}</signature></signatureDetails></signaturePerson></signatureInfo></formData>")
    edgar.docs = {DEC: schedule("0001640147", party(record, "0001640147"), FISCHER),
                  NOV: schedule("0001640147", party(older, "0001640147"), FISCHER, OASIS).replace("</formData>", signature)}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    before = it_db.run_command("MATCH (p:Person {sec_cik: '0001640147'}) RETURN p.full_name AS n, p.aliases AS al")
    assert len(before) == 1 and _history(edgar)["written"] == 1
    assert it_db.run_command("MATCH (p:Person {sec_cik: '0001640147'}) RETURN p.full_name AS n, p.aliases AS al") == before


PELTZ, FUND = "0000928265", "0001691893"


def _numbers(it_db):
    """party → (its id, its CIK), over every group"""
    return {r["n"]: (r["id"], r["c"]) for r in it_db.run_command(
        "MATCH (m)-[:MEMBER_OF]->(:VotingGroup) RETURN coalesce(m.name, m.full_name) AS n, m.id AS id, m.sec_cik AS c")}


def _trian(edgar, person=PELTZ, fund=FUND, name="Nelson Peltz"):
    """Wendy's, 2026: October's statement ticks "no CIK" for everybody, February's gives the numbers."""
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, party(name), party("Trian Strategic Fund G-II, L.P.", None, "PN")),
                  NOV: schedule("0001582090", OASIS, FISCHER, party(name, person),
                                party("Trian Strategic Fund G-II, L.P.", fund, "PN"))}
    edgar.filed = FILED[:2]
    edgar.names = {PELTZ: "PELTZ NELSON", FUND: "Trian Strategic Fund-G II, L.P."}


def test_a_party_takes_the_number_the_statement_before_gives(it_db, edgar):
    """findings item 276: the name found the member, and the number beside it was dropped."""
    _trian(edgar)
    _newest(it_db, edgar)
    old_id, cik = _numbers(it_db)["Nelson Peltz"]
    assert cik is None
    assert _history(edgar)["written"] == 1
    now = _numbers(it_db)
    assert now["Nelson Peltz"] == (f"sec:{PELTZ}", PELTZ) and now["Trian Strategic Fund G-II, L.P."] == (f"sec:{FUND}", FUND)
    assert it_db.run_command("MATCH (m:MergedId {old_id: $o}) RETURN m.new_id AS n", {"o": old_id}) == [{"n": f"sec:{PELTZ}"}]
    assert _lines(it_db)["Nelson Peltz"] == ("2026-11-03", None, "oldest_statement") and len(now) == 4


@pytest.mark.parametrize("names", [
    {PELTZ: "PELTZ MATTHEW", FUND: "Trian Strategic Fund G-II GP, LLC"},        # another person, the general partner
    {PELTZ: "PELTZ NELSON JR", FUND: "Trian Strategic Fund G-II, LLC"},         # the son, another legal form
    {},                                                                        # no number of EDGAR's (Jennifer Stier's)
], ids=["another party's", "close, and not it", "nobody's"])
def test_a_number_edgar_knows_under_another_name_is_not_taken(it_db, edgar, names):
    _trian(edgar)
    edgar.names = names
    _newest(it_db, edgar)
    before = _numbers(it_db)
    assert _history(edgar)["written"] == 1 and _numbers(it_db) == before
    assert before["Nelson Peltz"][1] is None and before["Trian Strategic Fund G-II, L.P."][1] is None


@pytest.mark.parametrize("label, field", [("Person", "full_name"), ("Entity", "name")])
def test_a_number_somebody_carries_is_not_taken(it_db, edgar, label, field):
    _trian(edgar)
    _newest(it_db, edgar)
    it_db.run_command(f"CREATE (:{label} {{id: 'x', {field}: 'Peltz N', sec_cik: $c}})", {"c": PELTZ})
    _history(edgar)
    assert _numbers(it_db)["Nelson Peltz"][1] is None
    assert len(it_db.run_command(f"MATCH (n:{label} {{sec_cik: $c}}) RETURN n.id AS id", {"c": PELTZ})) == 1


def test_the_number_the_newest_statement_gives_stays(it_db, edgar):
    _trian(edgar)
    edgar.docs[DEC] = schedule("0001582090", OASIS, FISCHER, party("Nelson Peltz", "0001999009"),
                               party("Trian Strategic Fund G-II, L.P.", "0001999010", "PN"))
    _newest(it_db, edgar)
    assert _history(edgar)["written"] == 1
    now = _numbers(it_db)
    assert now["Nelson Peltz"] == ("sec:0001999009", "0001999009")
    assert now["Trian Strategic Fund G-II, L.P."] == ("sec:0001999010", "0001999010")


def test_a_record_lost_to_the_network_is_asked_for_again(it_db, edgar):
    _trian(edgar)
    _newest(it_db, edgar)
    edgar.lost = {PELTZ}
    assert _history(edgar)["lost"] >= 1 and _numbers(it_db)["Nelson Peltz"][1] is None
    edgar.lost = set()
    assert _history(edgar)["written"] == 1 and _numbers(it_db)["Nelson Peltz"][1] == PELTZ


def test_a_name_that_fits_two_members_is_neither(it_db, edgar):
    from app.scraper.sec_writer import parties_the_group_has
    edgar.docs[DEC] = schedule("0001582090", OASIS, party("Foo Capital LP", "0001999001", "PN"), party("Foo Capital LLC", "0001999002", "OO"))
    _newest(it_db, edgar)
    [group] = it_db.run_command("MATCH (g:VotingGroup) RETURN g.id AS id")
    assert parties_the_group_has(group["id"], [("Foo Capital L.L.P.", None)]) == [None]
    assert parties_the_group_has(group["id"], [("Foo Capital L.L.P.", None), ("Foo Capital LP", None)]) == [
        {"id": "sec:0001999002", "label": "Entity", "cik": "0001999002"},
        {"id": "sec:0001999001", "label": "Entity", "cik": "0001999001"}]


@pytest.mark.parametrize("known", [True, False], ids=["a party the group has", "one it never had"])
def test_a_persons_number_on_a_companys_block_changes_neither(it_db, edgar, known):
    """W. R. Berkley's 13D/A of 2025-12-11 gives the father's own number to the
    family's LLC, and names him without one."""
    him, llc = party("William R. Berkley", "0000918186"), party("WR Berkley & Others LLC", None, "HC")
    edgar.docs = {DEC: schedule("0000918186", him, FISCHER, OASIS, *([llc] if known else [])),
                  NOV: schedule("0000918186", party("WR Berkley & Others LLC", "0000918186", "HC"), FISCHER, OASIS,
                                party("William R. Berkley"))}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    _history(edgar)
    assert it_db.run_command("MATCH (p:Person {sec_cik: '0000918186'}) RETURN p.full_name AS n, p.id AS id") == [
        {"n": "William R. Berkley", "id": "sec:0000918186"}]
    assert it_db.run_command("MATCH (e:Entity) WHERE e.name = 'WR Berkley & Others LLC' RETURN e.sec_cik AS c") == [{"c": None}]
    lines = _lines(it_db)
    assert len(lines) == 4 and lines["William R. Berkley"] == ("2026-11-03", None, "oldest_statement")
    assert lines["WR Berkley & Others LLC"][1] == (None if known else "2026-12-22")


@pytest.mark.parametrize("first", ["LP", "LLC"])
def test_two_parties_of_one_name_and_two_forms_are_two(it_db, edgar, first):
    """The fund stays and its general partner of the same name leaves: each is
    told by its number, and the name that fits both is nobody's proof."""
    lp, llc = party("Foo Capital LP", "0001999001", "PN"), party("Foo Capital LLC", "0001999002", "OO")
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, lp),
                  NOV: schedule("0001582090", OASIS, FISCHER, *((lp, llc) if first == "LP" else (llc, lp)))}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    _history(edgar)
    lines = _lines(it_db)
    assert lines["Foo Capital LP"] == ("2026-11-03", None, "oldest_statement")
    assert lines["Foo Capital LLC"] == ("2026-11-03", "2026-12-22", "oldest_statement")


def test_a_father_and_a_son_are_two(it_db, edgar):
    edgar.docs = {DEC: schedule("0001582090", OASIS, FISCHER, party("William R. Berkley, Jr.")),
                  NOV: schedule("0001582090", OASIS, FISCHER, party("William R. Berkley"))}
    edgar.filed = FILED[:2]
    _newest(it_db, edgar)
    _history(edgar)
    assert _lines(it_db)["William R. Berkley"] == ("2026-11-03", "2026-12-22", "oldest_statement")


def test_only_the_structured_schedule_13ds_are_opened(it_db, edgar):
    """No text statement (option B2), and no 13G: its co-filers are no group."""
    text, passive = "0001104659-26-000008", "0001104659-26-000007"
    edgar.docs.update({text: DOCS[SEP], passive: DOCS[SEP]})
    edgar.filed = [*FILED[:2], ("SC 13D/A", "2026-10-02", text), ("SCHEDULE 13G/A", "2026-10-01", passive)]
    _newest(it_db, edgar)
    assert _history(edgar)["read"] == 1 and set(edgar.asked) == {NOV}


def test_a_company_without_a_group_is_asked_nothing(it_db, edgar):
    it_db.run_command("CREATE (:Entity {id: $i, name: 'Vail', type: 'company', sec_cik: $c})", {"i": VAIL, "c": ISSUER})
    assert _history(edgar) == {"groups": 0, "read": 0, "written": 0, "schedules": 0, "lost": 0} and edgar.asked == []


def test_the_whole_graph_pass_goes_on_after_a_company_it_cannot_read(it_db, edgar):
    _newest(it_db, edgar)
    it_db.run_command("CREATE (:Entity {id: 'a', name: 'A Broken Co', type: 'company', sec_cik: '0000000001'})")
    it_db.run_command("CREATE (:Entity {id: 'b', name: 'No Number Co', type: 'company'})")
    for eid in ("a", "b"):
        it_db.run_command("MATCH (e:Entity {id: $e}) CREATE (:VotingGroup {id: $g, name: 'x', member_keys: ['|x']})"
                          "-[:OWNS {source_id: 'sec-edgar', source_date: '2026-01-01'}]->(e)", {"e": eid, "g": "g" + eid})
    record = edgar.record

    def broken(cik, *a, **k):
        if cik == "0000000001":
            raise httpx.ReadTimeout("stalled")
        return record(cik)
    with patch.object(sec_client, "_submissions", side_effect=broken):
        out = group_history.write_group_histories()
    assert (out["companies"], out["groups"], out["read"], out["written"], out["failed"]) == (2, 1, 2, 2, 1)
    assert out["lines"] == [f"{ISSUER_NAME}: 2 older statement(s) of its 13D groups"]
    assert _lines(it_db)["Robert Chapek"][1] == "2026-12-22"


def _scrape(edgar, failed=()):
    [found] = sec_13dg.read_group_statements(ISSUER_NAME, ISSUER, [
        {"form_type": "SCHEDULE 13D/A", "file_date": "2026-12-22", "accession": DEC, "index_url": f"https://x.test/{DEC}-index.htm"}])
    data = {"cik": ISSUER, "name": ISSUER_NAME, "lei": None, "former_names": [], "ownership_filings": [found], "holdings": [],
            "executives": [], "shares_outstanding": None, "shares_outstanding_detail": None, "failed_sections": list(failed)}
    with patch("app.scraper.sec_edgar.scrape_company", return_value=data), \
         patch("app.scraper.sources.get_source_enabled", return_value=True), \
         patch("app.scraper.sec_filer.fetch_filer_country", return_value="US"), \
         patch("app.scraper.sec_filer.fetch_filer_headquarters", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_website", return_value=None), \
         patch("app.scraper.sec_filer.fetch_filer_sic", return_value=None), \
         patch("app.scraper.sec_insiders.fetch_departures", return_value=[]), \
         patch("app.scraper.sec_class_end.class_ends", return_value=[]), \
         patch("app.scraper.table_pass.read_table_and_close", return_value={}), \
         patch("app.scraper.graph_writer._geocode_after_scrape", return_value={}):
        return runner_sec.run_scrape_sec_edgar(ISSUER_NAME)


def test_a_company_scrape_reads_its_groups_history(it_db, edgar):
    assert _scrape(edgar)["status"] == "ok"
    assert _lines(it_db)["Robert Chapek"] == ("2026-09-29", "2026-12-22", "oldest_statement")


def test_a_scrape_that_lost_the_owners_leaves_the_history_alone(it_db, edgar):
    _scrape(edgar, failed=["13D/G owners"])
    assert set(_lines(it_db)) == {"Oasis Management Co Ltd.", "Seth Fischer"}


def test_the_scrape_stands_without_the_history(it_db, edgar):
    with patch.object(group_history, "write_group_history", side_effect=RuntimeError("boom")):
        assert _scrape(edgar)["status"] == "ok"
    assert set(_lines(it_db)) == {"Oasis Management Co Ltd.", "Seth Fischer"}
