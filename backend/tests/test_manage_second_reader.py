"""`manage.py second-reader`: when it refuses to run, what it passes on and what it says of its run."""
import argparse

import pytest

import manage

DONE = {"tables": 640, "to_ask": 3, "worst_case": 21_300, "waiting": 0, "answered": 2, "no_answer": 1, "unanswered": 0,
        "input_tokens": 9_100, "output_tokens": 1_900, "stopped": None,
        "lines": ["EchoStar Corporation: Charles W. Ergen: 50.9 % of Class A  →  Charles W. Ergen: 50.9 % of Class A, 90.3 % of the votes"]}


def _args(**over):
    return argparse.Namespace(**{"company": None, "limit": None, "dry_run": False, "model": None, "again": False,
                                 "token_limit": None, "wait": None, "db_url": None, **over})


@pytest.fixture
def asked(monkeypatch):
    """Every setting in place, and the runs asked for in a list."""
    from app.config import settings
    from app.scraper import footnote_model, second_reader_ask
    for name, value in (("SCRAPER_ENABLED", True), ("SCRAPER_SEC_EDGAR_ENABLED", True), ("ANTHROPIC_API_KEY", "x"),
                        ("FOOTNOTE_TOKENS_PER_RUN", 500_000), ("FOOTNOTE_TOKENS_PER_MONTH", 2_000_000)):
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(footnote_model, "left", lambda: {"run": 400_000, "month": 1_900_000})
    monkeypatch.setattr(footnote_model, "usage", lambda: {"input_tokens": 90_000, "output_tokens": 10_000, "requests": 25, "reserved": 0})
    runs = []
    monkeypatch.setattr(second_reader_ask, "read_tables",
                        lambda **kw: runs.append({**kw, "per_run": settings.FOOTNOTE_TOKENS_PER_RUN}) or dict(asked_result))
    asked_result = dict(DONE)
    runs.append(asked_result)
    return runs


def test_it_says_what_the_model_read_otherwise_and_what_it_cost(asked, capsys):
    manage.cmd_second_reader(_args())
    out = capsys.readouterr().out
    assert "→  Charles W. Ergen: 50.9 % of Class A, 90.3 % of the votes" in out
    assert "2 of 640 tables read by claude-opus-5-6, 1 without a usable answer, 0 not answered; 9,100 tokens in, 1,900 out" in out
    assert "the answers reach the graph with the next table pass" in out and "this month 90,000 in" in out
    assert asked[1:] == [{"company": None, "limit": None, "dry_run": False, "model": "claude-opus-5-6", "again": False,
                          "wait": 90, "per_run": 500_000}]


def test_a_dry_run_needs_no_key_and_names_the_batches_on_their_way(asked, capsys, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    asked[0].update(waiting=1, answered=0)
    manage.cmd_second_reader(_args(dry_run=True))
    out = capsys.readouterr().out
    assert "3 of 640 tables claude-opus-5-6 has not read yet: at most 21,300 tokens" in out
    assert "1 batch(es) of an earlier run are on their way" in out and "the answers reach the graph" not in out


@pytest.mark.parametrize("off, args, says", [
    ("SCRAPER_ENABLED", {}, "second-reader reads EDGAR"),
    ("SCRAPER_SEC_EDGAR_ENABLED", {"dry_run": True}, "second-reader reads EDGAR"),
    ("ANTHROPIC_API_KEY", {}, "set ANTHROPIC_API_KEY"),
    # enough for the footnotes, not for the tables
    (None, {"model": "claude-opus-5-5"}, "claude-opus-5-5 is below the minimum model (claude-opus-5-6)")])
def test_it_does_not_start(asked, capsys, monkeypatch, off, args, says):
    from app.config import settings
    if off:
        monkeypatch.setattr(settings, off, "" if off.endswith("KEY") else False)
    with pytest.raises(SystemExit) as stop:
        manage.cmd_second_reader(_args(**args))
    assert stop.value.code == 1 and says in capsys.readouterr().out and len(asked) == 1


def test_the_limits_of_one_run_are_passed_on(asked, capsys):
    manage.cmd_second_reader(_args(token_limit=3_000_000, wait=0, limit=5, company="EchoStar", model="claude-fable-5-2"))
    assert asked[1] == {"company": "EchoStar", "limit": 5, "dry_run": False, "model": "claude-fable-5-2", "again": False,
                        "wait": 0, "per_run": 3_000_000}


def test_a_run_that_was_stopped_says_why_and_fails(asked, capsys):
    asked[0].update(stopped="the token limit of this run is reached")
    with pytest.raises(SystemExit) as stop:
        manage.cmd_second_reader(_args())
    assert stop.value.code == 1 and "! stopped: the token limit of this run is reached" in capsys.readouterr().out
