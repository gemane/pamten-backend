"""`manage.py sec-13f`: what the command says for each answer of the run."""
import argparse
from unittest.mock import patch

import pytest

import manage

READ = {"company": "Berkshire Hathaway", "total": 358, "period": "2026-09-30", "cusip": "084670702",
        "filings_fetched": 361, "filings_total": 7369, "shares_outstanding": 1_404_286_070, "searches_failed": 0,
        "tables_failed": 0}


def _run(capsys, **result):
    args = argparse.Namespace(company="Berkshire Hathaway", limit=100, window_days=None, force=False)
    code = 0
    with patch("app.scraper.runner_sec_filings.run_sec_13f", return_value=result):
        try:
            manage.cmd_sec_13f(args)
        except SystemExit as exc:
            code = exc.code
    return code, capsys.readouterr().out


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    # the command switches the scraper on for its process: not for the other tests
    from app.config import settings
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", False)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", False)


def test_a_whole_run_says_what_it_wrote(capsys):
    code, out = _run(capsys, status="ok", **READ)
    assert code == 0 and "358 holder edges" in out and "1,404,286,070" in out and "PARTIAL" not in out


def test_a_partial_run_says_what_it_wrote_and_what_it_lost(capsys):
    """Findings item 343: since item 331 a run that lost a search is `partial`,
    and the command answered "No entity in the graph matches" over 358 holders."""
    code, out = _run(capsys, status="partial", **{**READ, "searches_failed": 4})
    assert code == 1, "a script must not take it for the quarter's reading"
    assert "358 holder edges" in out and "PARTIAL: 4 search(es)" in out and "No entity" not in out


def test_a_filing_not_read_is_a_loss_too(capsys):
    """Findings item 362."""
    code, out = _run(capsys, status="partial", **{**READ, "tables_failed": 2})
    assert code == 1 and "PARTIAL: 0 search(es)" in out and "2 filing(s) not read" in out


def test_an_unknown_company_is_still_said_to_be_one(capsys):
    code, out = _run(capsys, status="no_results", company="X", total=0)
    assert code == 1 and "No entity in the graph matches" in out and "holder edges" not in out
