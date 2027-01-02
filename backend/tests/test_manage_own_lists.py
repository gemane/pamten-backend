"""`manage.py mark-own-lists`: what the step says of its run."""
import argparse
from collections import Counter
from unittest.mock import patch

import pytest

import manage

RES = {"holders": 660, "asked": 749, "set": 90, "kept": 500, "ended": 12, "cleared": 3, "there": 210, "failed": 0,
       "left": Counter({"the list leaves out most of what was reported": 40}),
       "in_force": 1500, "newer": 900, "newer_changed": 880, "gone": 21, "stand": Counter({"the list of the statement's own day has another count": 579}),
       "two_classes": 13, "beside": 70, "changed": 4, "issued": 32, "issued_changed": 1,
       "lines": ["Example Capital Management: 2 of 3 by its list of 2026-09-30, and 4 whose statement is older"]}


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", True)


def _run(capsys, dry_run=False):
    with patch("app.scraper.own_lists.mark_all", return_value=RES) as asked:
        manage.cmd_mark_own_lists(argparse.Namespace(dry_run=dry_run, holder=None, db_url=None))
    assert asked.call_args.kwargs == {"dry_run": dry_run, "holder": None}
    return capsys.readouterr().out


def test_the_statements_in_force_have_a_line_of_their_own(capsys):
    """Findings item 493: beside those that have run out, which are another number."""
    out = _run(capsys)
    assert "about 749 holding(s): 590 named there (500 as before, 210 with a report as new as the list), 12 ended, 3 dimmed again; " in out
    assert ("1500 holding(s) by a statement in force have a list of a later day: 900 with its count (880 changed), 21 ended; "
            "579 the list of the statement's own day has another count") in out
    assert "and 4 whose statement is older" in out and "dry run" not in out


def test_a_dry_run_says_so(capsys):
    assert "dry run, nothing written" in _run(capsys, dry_run=True)
