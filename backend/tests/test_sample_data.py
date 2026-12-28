"""The sample data: numbers that cannot exist, rows that fit together, and a command that writes into
nobody's real database (what it writes: integration/test_sample_data_it.py)."""
import argparse
import os
import re
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from app.auth.password_policy import password_policy_error
from app.config import settings

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import manage  # noqa: E402
import sample_data as sample  # noqa: E402

PAGE = (Path(__file__).resolve().parents[2] / "docs" / "sample-data.md").read_text(encoding="utf-8")
KEYS = {c["key"] for c in sample.COMPANIES}
UK_NUMBERS = {row[0] for row in sample.UK_COMPANIES}


# ── Nobody real ──────────────────────────────────────────────────────────────

def test_no_lei_in_it_can_be_anybodys():
    """The last two characters of an LEI are check digits: the whole, read as a number with A = 10 to
    Z = 35, leaves 1 when divided by 97 (ISO 17442). These leave something else."""
    leis = [sample.lei(key) for key in KEYS]
    assert len(set(leis)) == len(sample.COMPANIES) == len(KEYS)
    for lei in leis:
        assert re.fullmatch(r"[A-Z0-9]{18}00", lei)
        assert int("".join(str(int(ch, 36)) for ch in lei)) % 97 != 1, lei


def test_the_other_numbers_lie_far_above_those_given_out():
    numbers = [n for _name, n, *_ in [*sample.PEOPLE.values(), *sample.FILERS.values()]]
    assert len(set(numbers)) == len(numbers)
    assert all(re.fullmatch(r"99999999\d\d", sample.cik(n)) for n in numbers)
    items = [sample.item(n) for n in [*(p[0] for p in sample.WIKIDATA_PEOPLE.values()), *(c[0] for c in sample.WIKIDATA_COMPANIES)]]
    assert len(set(items)) == len(items) and all(re.fullmatch(r"Q999\d{8}", i) for i in items)
    assert all(re.fullmatch(r"ZZ\d{6}", n) for n in UK_NUMBERS)


def test_every_address_in_it_is_a_reserved_one():
    text = Path(sample.__file__).read_text(encoding="utf-8")
    assert set(re.findall(r"[\w.]+@([\w.]+)", text)) == {"example.com"}
    assert set(re.findall(r"https?://([\w.]+)", text)) == {"www.example.com", "www.sec.gov", "www.wikidata.org"}


# ── Rows that fit together ───────────────────────────────────────────────────

def test_every_row_names_a_company_or_person_there_is():
    """An importer leaves a link to somebody it does not know out, and says so in a log line only."""
    assert {r[side] for r in sample.PARENTS for side in ("child", "parent")} <= KEYS
    assert {c["merged"][0] for c in sample.COMPANIES if c.get("merged")} <= KEYS
    assert {key for key, _why in sample.NO_PARENT} <= KEYS
    assert {c[2] for c in sample.WIKIDATA_COMPANIES} <= KEYS
    assert {key for *_, key in sample.FILERS.values() if key} <= KEYS
    assert {n for c in sample.COMPANIES if (n := c.get("number"))} <= UK_NUMBERS
    owners = {row[1] for row in sample.UK_OWNERS}
    assert {row[0] for row in sample.UK_OWNERS} | {o[1] for o in owners if isinstance(o, tuple) and o[1]} <= UK_NUMBERS
    assert {o for o in owners if isinstance(o, str)} | {row[0] for row in sample.UK_OFFICERS} <= set(sample.PEOPLE_UK)
    assert {who for who, *_ in [*sample.POSITIONS, *sample.INSIDERS]} | set(sample.WIKIDATA_PEOPLE) <= set(sample.PEOPLE)
    assert {who for who, *_ in sample.STATEMENTS} | set(sample.ACTIVITY) <= set(sample.FILERS)
    assert {c[f] for c in sample.COMPANIES for f in ("city", "hq") if c.get(f)} | {r[6] for r in sample.UK_COMPANIES} <= set(sample.PLACES)


def test_the_page_gives_the_accounts_the_command_makes():
    assert password_policy_error(sample.PASSWORD) is None
    assert f"`{sample.PASSWORD}`" in PAGE
    assert re.findall(r"^\| `(\S+@\S+)` \|", PAGE, re.M) == list(sample.ACCOUNTS)
    assert set(sample.ACCOUNTS.values()) == {"viewer", "contributor", "moderator", "admin"}


# ── The command ──────────────────────────────────────────────────────────────

@pytest.fixture
def database(monkeypatch):
    """A developer's empty database, as the command sees it; `write` only notes that it was called."""
    monkeypatch.setattr(settings, "ARCADEDB_URL", "http://localhost:2480")
    monkeypatch.setattr(settings, "DEBUG", True)
    state = {"companies": 0, "finished": False, "written": 0}

    def answer(sql, params=None):
        if "count(*)" in sql:
            return [{"n": state["companies"]}]
        return [{"id": "x"}] if state["finished"] else []

    def write():
        state["written"] += 1
        return {"Entity": 45}
    with patch("app.db.arcadedb.run_sql", side_effect=answer), patch.object(sample, "write", side_effect=write), \
         patch("app.db.schema.ensure_indexes", return_value={"ok": [], "failed": [], "skipped": False}) as schema:
        state["schema"] = schema
        yield state


def _run():
    manage.cmd_sample_data(argparse.Namespace())


def _refused(capsys) -> str:
    with pytest.raises(SystemExit) as end:
        _run()
    assert end.value.code == 1
    return capsys.readouterr().out


def test_an_empty_database_on_this_computer_is_filled(database, capsys):
    _run()
    assert database["written"] == 1 and database["schema"].call_count == 1
    said = capsys.readouterr().out
    assert "45 Entity" in said and sample.PASSWORD in said and "admin@example.com" in said


@pytest.mark.parametrize("url", ["https://dev-db.example.com", "http://10.0.0.5:2480", "http://localhost.example.com:2480"])
def test_no_database_on_another_computer_is_touched(database, capsys, monkeypatch, url):
    monkeypatch.setattr(settings, "ARCADEDB_URL", url)
    assert "on this computer only" in _refused(capsys)
    assert not database["written"] and not database["schema"].called              # not even the schema


def test_none_that_runs_without_debug_either(database, capsys, monkeypatch):
    monkeypatch.setattr(settings, "DEBUG", False)
    assert "DEBUG is off" in _refused(capsys)
    assert not database["written"] and not database["schema"].called


def test_nothing_is_written_beside_other_companies(database, capsys):
    database["companies"] = 1234
    said = _refused(capsys)
    assert "holds 1,234 companies already" in said and "docker compose down -v" in said
    assert not database["written"]


def test_a_second_run_says_so_and_ends_well(database, capsys):
    database.update(companies=45, finished=True)
    _run()
    assert "nothing changed" in capsys.readouterr().out and not database["written"]


def test_no_step_may_ask_anybody_whatever_the_settings_say(monkeypatch):
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "GEOCODING_ENABLED", True)
    seen = []
    steps = ("_gleif", "_uk", "_sec", "_wikidata", "_finish", "_places", "_reports", "_accounts")
    for step in steps:
        monkeypatch.setattr(sample, step, lambda *_, step=step: seen.append(
            (step, settings.SCRAPER_ENABLED, settings.GEOCODING_ENABLED)))
    with patch("app.db.arcadedb.run_sql", return_value=[{"n": 1}]):
        sample.write()
    assert seen == [(step, False, False) for step in steps]                  # the accounts last: they mark the end
