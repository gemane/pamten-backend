"""`manage.py write-table-statements` and `close-absent-from-table`: what the two halves of the table pass say of their run."""
import argparse
from unittest.mock import patch

import pytest

import manage

READ = {"companies": 680, "read": 679, "tables": 656, "failed": 1, "statements": 12, "older": 3400,
        "no_table": 21, "in_force": 90,
        "lines": ["GCI Liberty Inc: 1 statement holders written — 13D/G filed since its DEF 14A of 2026-03-12"]}


def _run(capsys, nobody):
    with patch("app.scraper.table_pass.write_table_statements", return_value={**READ, "nobody": nobody}):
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


def test_the_companies_without_a_table_have_a_line_of_their_own(capsys):
    """Findings item 492."""
    assert "90 more at the 21 companies that have no ownership table" in _run(capsys, [])


CLOSED = {"companies": 680, "tables": 656, "read": 679, "failed": 0, "closed": 3, "written": 900, "taken_over": 0, "overtaken": 0,
          "statements": 0, "older": 0, "by_parent": 0, "exited": 0, "lost": 0, "counted_in": 0, "voting": 0, "lines": []}


@pytest.mark.parametrize("in_force, unasked", [(0, 0), (6, 0), (0, 2)])
def test_what_the_first_half_did_not_read_of_them_the_second_names(capsys, in_force, unasked):
    with patch("app.scraper.table_pass.close_absent_from_tables", return_value={**CLOSED, "in_force": in_force, "unasked": unasked}):
        manage.cmd_close_absent_from_table(argparse.Namespace(limit=None, db_url=None))
    out = capsys.readouterr().out
    assert ("at companies that have no ownership table" in out) is ("6 holders written at companies" in out) is (in_force == 6)
    assert ("companies without an ownership table" in out) is ("! 2 companies without" in out) is (unasked == 2)
