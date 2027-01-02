"""The older statements of a 13D group, read for their parties (findings item
339, option B1): which are read, and whose they are. The writing is tested
against a real database (tests/integration/test_group_history_it.py)."""
from unittest.mock import patch

import httpx
import pytest

from app.scraper import group_history, sec_13dg, sec_client, sec_filer
from app.scraper.sec_writer import GroupStatement
from tests.scraper.group_history_docs import ISSUER, ISSUER_NAME, party, schedule

A, B, C, D, E = ("0000000001|a", "0000000002|b", "|c", "|d", "|e")


def _statement(day, *keys, continues=(), share_class="Common Stock", no=None):
    parties = [k.split("|") for k in keys]
    return {"file_date": day, "investor_name": parties[0][1], "investor_cik": parties[0][0] or None,
            "group_members": [{"name": n, "cik": c or None} for c, n in parties[1:]], "continues": list(continues), "amendment_no": no,
            "share_class": share_class, "entry": {"file_date": day, "accession": f"{day}|{'|'.join(keys)}"}}


def _group(gid="g", day="2026-12-22", roster=(A, B, C), chain=(), share_class="Common Stock", no=None):
    return {"id": gid, "day": day, "share_class": share_class, "statements": [GroupStatement(day, list(roster), list(chain), no)],
            "entry": {"file_date": day, "accession": f"{day}|{gid}"}}


def _whose(statement, *groups):
    found = group_history._group_of(statement, list(groups))
    return found and found["id"]


def test_an_older_statement_with_a_matching_roster_is_the_groups():
    assert _whose(_statement("2026-11-03", A, B, D), _group()) == "g"


@pytest.mark.parametrize("day", ["2026-12-22", "2027-01-05", ""])
def test_a_statement_of_the_same_day_or_a_newer_one_is_no_older_one(day):
    assert _whose(_statement(day, A, B, C), _group()) is None


def test_one_shared_party_is_no_proof_unless_the_group_names_the_day():
    alone = _statement("2026-07-18", A, D, E)
    assert _whose(alone, _group()) is None
    assert _whose(alone, _group(chain=["2026-07-18"])) == "g"
    assert _whose(_statement("2026-07-18", D, E), _group(chain=["2026-07-18"])) is None      # the day alone neither


def test_an_older_statement_of_the_schedule_under_another_filer():
    """Findings item 383: the group's statement is No. 8, filed by a party of No. 5, and both name the first of them alone."""
    chain, group = ["2024-11-08", "2026-10-31"], ["2024-11-08", "2025-12-31"]
    older = _statement("2026-03-20", D, E, "|a", continues=group, no=5)                       # A without its number
    assert _whose(older, _group(chain=chain, no=8)) == "g"
    assert _whose(older, _group(chain=chain, no=5)) is None and _whose(older, _group(chain=chain)) is None
    assert _whose(older, _group(roster=(B, C, A), chain=chain, no=8)) is None                  # who files the later one is not in it


def test_an_older_statement_of_another_schedule_of_the_family():
    """Findings item 394: Ksenia I. Zyuzina's statements on Mechel are no older ones of Igor V. Zyuzin's, whose number is the lower."""
    group = _group(roster=(A, C, D, E), chain=["2024-11-08"], no=5)
    older = {"continues": ["2025-08-01"], "share_class": "Common Stock"}
    assert _whose(_statement("2026-03-20", B, C, D, E, no=26, **older), group) is None
    assert _whose(_statement("2026-03-20", B, C, D, E, no=4, **older), group) == "g"
    assert _whose(_statement("2026-03-20", B, C, D, E, A, no=26, **older), group) == "g"       # who files the group's signs it


def test_a_statement_is_asked_of_every_one_known_to_be_the_groups():
    """No. 4 has nothing in common with No. 8, and is known by No. 5, which this pass has read before it."""
    group = _group(roster=(A, B, C), chain=["2024-11-08"], no=8)
    first = _statement("2025-08-01", D, E, continues=["2024-11-08"], no=4)
    assert _whose(first, group) is None
    group["statements"].append(group_history._told(_statement("2026-03-20", E, D, A, continues=["2024-11-08", "2025-08-01"], no=5)))
    assert _whose(first, group) == "g"
    alone = _group(roster=(A, B, C), chain=["2025-08-01"], no=8)                               # the day named by a statement that shares nobody
    assert _whose(first, alone) is None


def test_a_roster_match_goes_before_a_named_day_and_the_closest_roster_wins():
    named, close, closer = _group("named", roster=(A, D, E), chain=["2026-07-18"]), _group("close"), \
        _group("closer", roster=(A, B, C, D))
    statement = _statement("2026-07-18", A, B, C, D)
    assert _whose(statement, _group("named", roster=(A,), chain=["2026-07-18"]), close) == "close"
    assert _whose(statement, named, close, closer) == _whose(statement, closer, close, named) == "closer"


def test_a_statement_about_another_class_is_not_the_groups():
    """Bio-Rad: one schedule per class, most of the parties the same (findings item 357)."""
    a, b = "Class A Common Stock", "Class B Common Stock"
    statement = _statement("2025-10-30", A, B, C, D, share_class=b)
    assert _whose(statement, _group(share_class=a)) is None
    assert _whose(statement, _group(share_class=a, chain=["2025-10-30"])) is None              # both classes, filed that day
    assert _whose(statement, _group("a", share_class=a), _group("b", roster=(A, C, D), share_class=b)) == "b"
    assert _whose(statement, _group(share_class=None)) == _whose(statement, _group(share_class="Common Stock")) == "g"


def test_a_newer_statement_of_the_group_waits_for_the_scrape():
    assert group_history._not_taken_yet(_statement("2027-01-05", A, B, D), [_group()])
    assert not group_history._not_taken_yet(_statement("2026-11-03", A, B, D), [_group()])
    assert not group_history._not_taken_yet(_statement("2027-01-05", D, E), [_group()])           # another group's
    # newer than the family's group about another class, older than its own: a scrape has been past it
    assert not group_history._not_taken_yet(_statement("2026-11-03", A, B, D), [_group(), _group("b", "2025-10-30")])


# ── a family's other schedule (findings item 358) ────────────────────────────

CLASS_A, CLASS_B = "Class A Common Stock", "Class B Common Stock"
NEWER_A, SAME_DAY_A = _group("a", "2026-12-16", share_class=CLASS_A), _group("a", "2025-10-30", share_class=CLASS_A)
#: a statement about Class A as old as the one about Class B: the two ran side by side
BESIDE = _statement("2025-10-28", A, B, C, share_class=CLASS_A)


def _passed_over(statement, *groups, read=(BESIDE,)):
    return group_history._passed_over(statement, list(groups), [*read, statement])


def test_the_other_schedules_newest_word_is_one_no_scrape_takes():
    b = _statement("2025-10-30", A, B, C, D, share_class=CLASS_B)
    assert _passed_over(b, NEWER_A)
    assert _passed_over(b, SAME_DAY_A, read=())                                          # both filed on one day
    assert not _passed_over(b, _group("a", "2025-10-01", share_class=CLASS_A))           # the newest of all: the next scrape takes it
    assert not _passed_over(b)                                                           # nobody of its parties here
    assert not _passed_over(b, _group("a", "2026-12-16", (D, E), share_class=CLASS_A))
    assert _passed_over(b, _group("a", "2026-12-16", (A, E), share_class=CLASS_A))       # one filer, who files with others
    assert not _passed_over(b, _group("a", "2026-12-16", (E, A), share_class=CLASS_A))   # … not a party of somebody else's


def test_the_other_schedule_with_a_group_of_its_own_is_only_brought_up_to_date():
    b = _statement("2025-10-30", A, B, C, D, share_class=CLASS_B)
    assert _passed_over(b, NEWER_A, _group("b", "2025-09-01", share_class=CLASS_B), read=())
    assert not _passed_over(b, NEWER_A, _group("b", "2025-10-30", share_class=CLASS_B))
    assert not _passed_over(b, NEWER_A, _group("b", "2026-02-01", share_class=CLASS_B))  # its older statement


def test_an_earlier_title_of_the_same_schedule_is_no_other_one():
    """A merger or a conversion gives the shares another letter: nothing about the new one is as old."""
    b = _statement("2025-10-30", A, B, C, D, share_class=CLASS_B)
    assert not _passed_over(b, NEWER_A, read=())
    assert not _passed_over(b, NEWER_A, read=[_statement("2026-03-01", A, B, C, share_class=CLASS_A)])
    assert not _passed_over(b, NEWER_A, read=[_statement("2025-10-28", D, E, share_class=CLASS_A)])      # somebody else's
    assert not _passed_over(b, NEWER_A, read=[_statement("2025-10-28", A, B, C)])                        # a title without a letter


@pytest.mark.parametrize("title", ["Common Stock", None, "Class A and Class B Common Stock", CLASS_A])
def test_a_title_that_contradicts_none_is_no_other_schedule(title):
    assert not _passed_over(_statement("2025-10-30", A, B, C, share_class=title), NEWER_A)


def test_its_schedule_is_read_from_its_day_back_and_newest_first():
    b, before, after = (_statement(day, A, B, C, share_class=CLASS_B) for day in ("2025-10-30", "2025-10-28", "2026-02-01"))
    stranger = _statement("2025-10-01", D, E, share_class=CLASS_B)
    own = _group("b", "2025-03-01", share_class=CLASS_B)
    rows = group_history._its_schedule(b, [NEWER_A, own], [after, before, BESIDE, stranger, b])
    assert rows == [b["entry"], before["entry"], own["entry"]]


# ── which statements are read ────────────────────────────────────────────────

OASIS, FISCHER = party("Oasis Management Co Ltd.", "0001582090", "OO"), party("Seth Fischer", "0001582091")


def _read(xml, form="SCHEDULE 13D/A", **kw):
    def text(url, *a, **k):
        if xml and url.endswith("primary_doc.xml"):
            return xml
        raise httpx.HTTPStatusError("404", request=httpx.Request("GET", url), response=httpx.Response(404))
    with patch.object(sec_client, "_get_text", side_effect=text), \
         patch.object(sec_filer, "fetch_former_names", return_value=[]), \
         patch.object(sec_filer, "fetch_filer_name", return_value=None), \
         patch("app.scraper.sec_names.lists_exactly", return_value=None):
        return sec_13dg.read_group_statements(ISSUER_NAME, ISSUER, [
            {"form_type": form, "file_date": "2026-11-03", "accession": "0001-26-1", "index_url": "https://x.test/i.htm"}], **kw)


def test_a_joint_statement_is_read_for_its_parties():
    [got] = _read(schedule("0001582090", OASIS, FISCHER, party("Robert Chapek")))
    assert got["entry"]["accession"] == "0001-26-1"                                       # the row it was read from
    assert (got["investor_name"], got["investor_cik"], got["file_date"]) == ("Oasis Management Co Ltd.", "0001582090", "2026-11-03")
    assert [(m["name"], m["cik"], m["type_code"]) for m in got["group_members"]] == [
        ("Seth Fischer", "0001582091", "IN"), ("Robert Chapek", None, "IN")]


@pytest.mark.parametrize("xml", [
    schedule("0001582090", OASIS),                                                       # one party
    schedule("0001582090", party("Oasis Management Co Ltd.", "0001582090", "OO", 0, 0),
             party("Seth Fischer", "0001582091", "IN", 0, 0)),                           # nothing held: an exit
    schedule("0001582090", OASIS, FISCHER, issuer="0000999999", issuer_name="Other Corp"),                         # about another company
    None,                                                                                # no fields: a text statement
], ids=["alone", "exit", "another issuer", "no xml"])
def test_what_is_no_statement_of_a_group_is_left_out(xml):
    assert _read(xml) == []


@pytest.mark.parametrize("shares, pct, heard", [(0, 0, True), ("", "", False)], ids=["nothing held", "nothing read"])
def test_an_exit_is_told_to_who_asks(shares, pct, heard):
    exits: list = []
    parties = party("Oasis Management Co Ltd.", "0001582090", "OO", shares, pct), party("Seth Fischer", "0001582091", "IN", shares, pct)
    assert _read(schedule("0001582090", *parties, title="Class B Common Stock"), exits=exits) == []
    assert [(e["investor_name"], e["share_class"], len(e["group_members"])) for e in exits] == (
        [("Oasis Management Co Ltd.", "Class B Common Stock", 1)] if heard else [])


# ── the command ──────────────────────────────────────────────────────────────

def _command(monkeypatch, capsys, on, **result):
    import argparse
    import manage
    from app.config import settings
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", on)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", on)
    code = 0
    with patch.object(group_history, "write_group_histories", return_value=result) as run:
        try:
            manage.cmd_write_group_history(argparse.Namespace(limit=3, anew=True, db_url=None))
        except SystemExit as exc:
            code = exc.code
    return code, capsys.readouterr().out, run


def test_the_command_says_what_it_read_and_wrote(monkeypatch, capsys):
    code, out, run = _command(monkeypatch, capsys, True, companies=198, groups=285, read=607, written=443, schedules=2, failed=1,
                              lost=2, lines=["VAIL RESORTS INC: 2 older statement(s) of its 13D groups"])
    run.assert_called_once_with(limit=3, anew=True)
    assert code == 0 and "  VAIL RESORTS INC: 2 older" in out
    assert ("443 older 13D statements of 285 groups and 2 schedules about another share class "
            "(607 statements on 198 companies read, 1 companies failed, 2 requests lost)") in out


def test_the_command_needs_the_scraper(monkeypatch, capsys):
    code, out, run = _command(monkeypatch, capsys, False)
    assert code == 1 and "SCRAPER_SEC_EDGAR_ENABLED=true" in out
    run.assert_not_called()
