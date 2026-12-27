"""An end that lies ahead is an announcement, not an end (findings item 415): the
one rule (`app.db.edge_filters`), and that everything which answers "what holds
today" asks it. What it does on real edges: tests/integration/test_announced_end_it.py."""
import pathlib
import re

import pytest

from app.db import edge_filters

APP = pathlib.Path(__file__).resolve().parents[1] / "app"


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    monkeypatch.setattr(edge_filters, "today", lambda: "2026-12-27")


@pytest.mark.parametrize("until, over", [
    (None, False), ("", False),                     # no end known
    ("2027-02-11", False), ("2026-12-28", False),   # announced
    ("2026-12-27", True), ("2018-03-31", True),     # the day itself counts, as `until <= as_of` does
    ("2027-00-00", False), ("2027-02-00", False),   # a year, a month ahead
    ("2026-00-00", True), ("2026-12-00", True),     # this year, this month: sorts before its days
])
def test_an_end_ahead_is_none_yet(until, over):
    assert edge_filters.has_ended(until) is over


def test_the_condition_says_the_same_in_cypher_and_in_sql():
    assert edge_filters.not_ended("r") == "(r.until IS NULL OR r.until > '2026-12-27')"
    assert edge_filters.not_ended() == "(until IS NULL OR until > '2026-12-27')"
    assert edge_filters.ended("r") == "(r.until IS NOT NULL AND r.until <= '2026-12-27')"
    assert edge_filters._active_clause("r", None) == edge_filters.not_ended("r")


def test_the_day_is_the_utc_day(monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.undo()
    assert edge_filters.today() == datetime.now(timezone.utc).date().isoformat()


#: "no end is known" is another question than "it holds today". Outside the scrapers, whose passes also look for a
#: statement without an end, only a source's own claim asks it: a re-read that states no end keeps the stored one
_ASKS_FOR_NO_END = {"claims.py"}


def test_what_answers_a_reader_asks_whether_it_has_ended():
    """A new read of holdings or seats that writes `until IS NULL` shows an announced departure as done."""
    bare = re.compile(r"\buntil IS NULL(?! OR\b)|get\(\"until\"\) is None", re.IGNORECASE)
    found = {}
    for path in APP.rglob("*.py"):
        name = path.relative_to(APP).as_posix()
        if name.startswith("scraper/") or name in _ASKS_FOR_NO_END or name == "db/edge_filters.py":
            continue
        hits = [n for n, line in enumerate(path.read_text().splitlines(), 1) if bare.search(line)]
        if hits:
            found[name] = hits
    assert found == {}, f"ask edge_filters.not_ended / has_ended instead: {found}"
