"""`manage.py init-schema`: what it says and how it ends (the bootstrap itself: test_schema.py,
against a real server: integration/test_create_database_it.py)."""
import os
import sys
from unittest.mock import patch

import pytest

from app.config import settings
from app.db.arcadedb import NoDatabase

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import manage  # noqa: E402

DONE = {"ok": ["CREATE …"] * 3, "failed": [], "skipped": False}


@pytest.fixture
def steps(monkeypatch):
    """The two steps the command takes, in the order it takes them."""
    taken = []
    monkeypatch.setattr(settings, "ARCADEDB_DATABASE", "owlgraph")
    with patch("app.db.arcadedb.create_database", side_effect=lambda: taken.append("create") or True) as create, \
         patch("app.db.schema.ensure_indexes", side_effect=lambda: taken.append("schema") or DONE) as schema:
        yield {"taken": taken, "create": create, "schema": schema}


def _run(*args):
    parsed = manage._build_parser().parse_args(["init-schema", *args])
    parsed.func(parsed)


def test_without_the_option_no_database_is_created(steps, capsys):
    _run()
    assert steps["taken"] == ["schema"]
    assert capsys.readouterr().out == "Schema bootstrap: 3 applied, 0 failed\n"


@pytest.mark.parametrize("created, says", [(True, "created."), (False, "is there already.")])
def test_with_it_the_database_comes_first(steps, capsys, created, says):
    steps["create"].side_effect = lambda: steps["taken"].append("create") or created
    _run("--create-database")
    assert steps["taken"] == ["create", "schema"]
    assert capsys.readouterr().out.splitlines()[0] == f"Database 'owlgraph' {says}"


@pytest.mark.parametrize("why", [NoDatabase("… refuses the user 'root' …"), ConnectionError("ArcadeDB unreachable: …")])
def test_a_database_that_cannot_be_created_ends_it(steps, capsys, why):
    steps["create"].side_effect = why
    with pytest.raises(SystemExit) as end:
        _run("--create-database")
    assert end.value.code == 1
    assert capsys.readouterr().out == f"No database created — {why}\n"
    steps["schema"].assert_not_called()


def test_a_skipped_bootstrap_ends_it_too(steps, capsys):
    steps["schema"].side_effect = lambda: {**DONE, "ok": [], "skipped": True}
    with pytest.raises(SystemExit) as end:
        _run()
    assert end.value.code == 1
    assert capsys.readouterr().out == ""                      # ensure_indexes has logged why
