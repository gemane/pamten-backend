"""An SEC seat claim says which record stated it (`filing_type`, 2026-10-25):
the writers pass it, every call site in the runner passes it, and the heal
fills what an old claim can still tell about itself."""
import pathlib
import re
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

from app.scraper import sec_writer
from app.scraper.officer_title import EVERY_OFFICE, OTHER_OFFICE

#: the runner and the pipelines that were part of it until 2026-11-25
RUNNERS = sorted((pathlib.Path(__file__).resolve().parents[1] / "app" / "scraper").glob("runner*.py"))


class TestFormLabel:
    @pytest.mark.parametrize("doc, label", [("4", "Form 4"), ("4/A", "Form 4"), ("3", "Form 3"),
                                            ("3/A", "Form 3"), (" 3 ", "Form 3"), (None, "Form 4"), ("", "Form 4")])
    def test_initial_statements_are_form_3_everything_else_form_4(self, doc, label):
        assert sec_writer.form_label(doc) == label


def _session(rows=()):
    session = MagicMock()
    session.run.return_value = list(rows)

    @contextmanager
    def _ctx():
        yield session
    return session, _ctx


@pytest.mark.usefixtures("fake_arcadedb")   # its helpers query past the mock (item 52)
class TestTheWritersPassIt:
    def test_a_seat_write_records_the_filing_on_its_claim(self):
        _, ctx = _session()
        with patch.object(sec_writer, "record_claim") as rc, patch.object(sec_writer.db, "get_session", ctx):
            sec_writer._upsert_role_sec("p1", "e1", "Director", "sec-edgar", source_url="u",
                                        source_date="2026-07-15", filing_type="Form 4")
        assert rc.call_args.kwargs["filing_type"] == "Form 4"
        assert rc.call_args.kwargs["role"] == "Director"

    def test_a_departure_hands_the_filing_to_the_closing_claim(self):
        _, ctx = _session(rows=[{"role": "CEO"}])
        with patch.object(sec_writer, "close_role_claim") as cc, patch.object(sec_writer.db, "get_session", ctx):
            closed = sec_writer._close_role_sec("p1", "e1", "2026-01-01", role="CEO", source_id="sec-edgar",
                                                source_url="u", filing_type="8-K", read_from="narrative")
        assert closed == 1
        kw = cc.call_args.kwargs
        assert kw["filing_type"] == "8-K" and kw["until"] == "2026-01-01"
        assert kw["until_source_url"] == "u" and kw["until_read_from"] == "narrative"
        assert kw["until_read_by_model"] is None

    def test_a_departure_a_model_read_says_which(self):
        _, ctx = _session(rows=[{"role": "CEO"}, {"role": "Director"}])
        with patch.object(sec_writer, "close_role_claim") as cc, patch.object(sec_writer.db, "get_session", ctx):
            sec_writer._close_role_sec("p1", "e1", "2026-01-01", source_id="sec-edgar", source_url="u", read_by_model="claude-opus-5-6")
        assert {c.kwargs["until_read_by_model"] for c in cc.call_args_list} == {"claude-opus-5-6"}

    def test_a_departure_without_a_role_ends_the_claim_of_every_seat(self):
        """Each seat has a claim of its own, and only the first got the end (findings item 423)."""
        _, ctx = _session(rows=[{"role": "CEO"}, {"role": "Director"}])
        with patch.object(sec_writer, "close_role_claim") as cc, patch.object(sec_writer.db, "get_session", ctx):
            assert sec_writer._close_role_sec("p1", "e1", "2026-01-01", source_id="sec-edgar", source_url="u") == 2
            assert [c.kwargs["role"] for c in cc.call_args_list] == ["CEO", "Director"]
            assert {(c.kwargs["until"], c.kwargs["until_source_url"]) for c in cc.call_args_list} == {("2026-01-01", "u")}
            sec_writer._close_role_sec("p1", "e1", "2026-01-01")            # a close nobody is cited for
        assert cc.call_count == 2

    def test_a_seat_that_cites_a_later_report_stays_open(self):
        """Who reported a holding after the "departure" is still there: 33 of the
        58 seats an 8-K had ended on dev were (findings item 471)."""
        _, ctx = _session(rows=[{"role": "CEO", "cites": "form-4-of-june"}, {"role": "Director", "cites": "proxy"}])
        with patch.object(sec_writer, "close_role_claim") as cc, patch.object(sec_writer.db, "get_session", ctx):
            assert sec_writer._close_role_sec("p1", "e1", "2026-05-01", source_id="sec-edgar", source_url="u",
                                              later=("form-4-of-june", "form-4-of-july")) == 1
        assert [c.kwargs["role"] for c in cc.call_args_list] == ["Director"]

    def test_without_one_the_claim_says_nothing(self):
        _, ctx = _session()
        with patch.object(sec_writer, "record_claim") as rc, patch.object(sec_writer.db, "get_session", ctx):
            sec_writer._upsert_role_sec("p1", "e1", "Director", "sec-edgar")
        assert rc.call_args.kwargs["filing_type"] is None


class TestWhichSeatsADepartureEnds:
    """`_ends_with`: the 8-K names an office, a kind of seats or nothing; the
    seat is called what its source calls it (findings item 471)."""
    SEATS = ("CEO", "Chief Financial Officer", "SVP, GC and Secretary", "SVP, Finance", "Interim CEO", "President, Automotive",
             "Director", "Board Member", "Chairman", "Chair and CEO", "Vice Chairman", "Executive Chairman", "Founder")

    @pytest.mark.parametrize("role, ended", [
        ("CEO", {"CEO"}),                                       # who is "Chair and CEO" may stay the chair
        ("Chief Executive Officer", {"CEO"}),
        ("CFO", {"Chief Financial Officer"}),
        ("General Counsel", {"SVP, GC and Secretary"}),
        ("Director", {"Director", "Board Member"}),
        ("Chairman", {"Chairman", "Executive Chairman"}),
        ("President", set()),                                   # of the company, not of a division
        (OTHER_OFFICE, {"SVP, Finance", "Interim CEO", "President, Automotive"}),
        (EVERY_OFFICE, {"CEO", "Chief Financial Officer", "SVP, GC and Secretary", "SVP, Finance", "Interim CEO",
                        "President, Automotive", "Chair and CEO"}),
        (None, set(SEATS) - {"Founder"}),
        ("", set(SEATS) - {"Founder"}),
    ])
    def test_by_what_it_names(self, role, ended):
        assert {seat for seat in self.SEATS if sec_writer._ends_with(role, seat)} == ended

    @pytest.mark.parametrize("role, keeps, ended", [
        ("Interim Chief Executive Officer", ["Senior Advisor"], {"Interim CEO"}),
        ("Senior Vice President, Finance", ["Vice President, Tax"], {"SVP, Finance"}),
        ("Senior Vice President, Finance and Tax", ["Vice President, Finance"], set()),
    ])
    def test_a_post_in_its_own_words(self, role, keeps, ended):
        """Where the graph has a name for neither the post given up nor the one kept (findings item 486)."""
        assert {seat for seat in self.SEATS if sec_writer._ends_with(role, seat, keeps)} == ended


class TestEveryRunnerCallSitePassesIt:
    _CALL = re.compile(r"_(?:upsert|close)_role_sec\((?P<args>.*?)\)\n", re.S)

    def test_each_seat_write_in_the_runner_names_its_filing(self):
        """The sibling-path rule: a Form D seat, a Form 3/4 seat, a "Former …"
        close and an 8-K close each say their record."""
        assert len(RUNNERS) == 5
        text = "\n".join(path.read_text() for path in RUNNERS)
        calls = [m.group("args") for m in self._CALL.finditer(text)]
        assert len(calls) >= 4
        assert all("filing_type=" in args for args in calls), [a[:60] for a in calls if "filing_type=" not in a]
        assert any('filing_type="Form D"' in a for a in calls)
        assert any('filing_type="8-K"' in a for a in calls)
        # the Form 3/4 seat, the "Former …" close, the "Former …" seat written
        # closed on a fresh read (findings item 74), and the close of any other seat of
        # who is "no longer subject to Section 16" (item 472)
        assert sum('form_label(exec_rec.get("document_type"))' in a for a in calls) == 4
