"""`manage.py write-table-statements`: what the command says of its run."""
import argparse
from unittest.mock import patch

import pytest

import manage

READ = {"companies": 680, "read": 679, "tables": 656, "failed": 1, "statements": 12, "older": 3400,
        "lines": ["GCI Liberty Inc: 1 statement holders written — 13D/G filed since its DEF 14A of 2026-03-12"]}


def _run(capsys, nobody):
    with patch("app.scraper.sec_writer.write_table_statements", return_value={**READ, "nobody": nobody}):
        manage.cmd_write_table_statements(argparse.Namespace(limit=None, db_url=None))
    return capsys.readouterr().out


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", True)


def test_the_tables_that_name_no_large_holder_are_named(capsys):
    """Findings item 384: seventy tables gave no row for months, and no line of the log said so."""
    out = _run(capsys, ["DIGITAL ALLY INC", "EXPAND ENERGY CORP"])
    assert "656 tables of 679 companies read, 1 failed" in out and "GCI Liberty Inc: 1 statement holders" in out
    assert "! 2 table(s) name no holder of 5 % or more" in out and "DIGITAL ALLY INC, EXPAND ENERGY CORP" in out


def test_nothing_is_said_when_every_table_names_one(capsys):
    assert "name no holder" not in _run(capsys, [])
