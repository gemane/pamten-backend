"""Creating the app's database on a server that has none, and what the app says until then
(findings item 447): the two answers it is told apart by are ArcadeDB's own."""
import uuid

import pytest

from app.config import settings
from app.db import arcadedb
from app.db.schema import ensure_indexes
from tests.integration.conftest import _server_command

pytestmark = pytest.mark.integration


@pytest.fixture
def server_without_our_database(_server, monkeypatch):
    url, (user, password) = _server
    name = f"owlgraph_it_{uuid.uuid4().hex[:12]}"
    for setting, value in {"ARCADEDB_URL": url, "ARCADEDB_USERNAME": user, "ARCADEDB_PASSWORD": password,
                           "ARCADEDB_DATABASE": name}.items():
        monkeypatch.setattr(settings, setting, value)
    arcadedb.close_client()
    yield name
    arcadedb.close_client()
    try:
        _server_command(url, (user, password), f"drop database {name}")
    except RuntimeError:
        pass                                                  # the test created none


def test_until_it_is_created_the_app_says_so_in_one_line(server_without_our_database, caplog):
    with pytest.raises(arcadedb.NoDatabase, match=f"has no database '{server_without_our_database}'"):
        arcadedb.run_query("MATCH (e:Entity) RETURN count(e) AS n")
    with caplog.at_level("WARNING"):
        assert ensure_indexes() == {"ok": [], "failed": [], "skipped": True}
    assert len(caplog.records) == 1 and "init-schema --create-database" in caplog.records[0].getMessage()


def test_it_is_created_once_and_takes_the_schema(server_without_our_database):
    assert arcadedb.create_database() is True
    assert ensure_indexes()["failed"] == []
    arcadedb.run_command("CREATE (e:Entity {id: 'e1', name: 'Kept', type: 'company'})")

    assert arcadedb.create_database() is False
    assert arcadedb.run_query("MATCH (e:Entity) RETURN e.name AS name") == [{"name": "Kept"}]


def test_a_refused_user_is_told_from_a_missing_database(server_without_our_database, monkeypatch):
    # a user nobody has: five wrong passwords would lock root out for the tests beside this one
    monkeypatch.setattr(settings, "ARCADEDB_USERNAME", f"nobody_{uuid.uuid4().hex[:8]}")
    arcadedb.close_client()
    for ask in (lambda: arcadedb.run_query("RETURN 1 AS one"), arcadedb.create_database):
        with pytest.raises(arcadedb.NoDatabase, match="refuses the user 'nobody_"):
            ask()
