"""Tests for the pooled ArcadeDB HTTP client."""

import httpx
import pytest
from unittest.mock import MagicMock, patch

from app.db import arcadedb


@pytest.fixture(autouse=True)
def _reset_client():
    arcadedb.close_client()
    yield
    arcadedb.close_client()


def test_get_client_is_a_reused_singleton():
    c1 = arcadedb._get_client()
    c2 = arcadedb._get_client()
    assert c1 is c2  # pooled, not rebuilt per call


def test_client_is_configured_with_keepalive_limits():
    c = arcadedb._get_client()
    assert isinstance(c, httpx.Client)
    pool = c._transport._pool
    assert pool._max_connections == 10
    assert pool._max_keepalive_connections == 5


def test_close_client_disposes_and_rebuilds():
    c1 = arcadedb._get_client()
    arcadedb.close_client()
    c2 = arcadedb._get_client()
    assert c1 is not c2  # a fresh client after close


def _fake_client(response=None, raise_exc=None):
    client = MagicMock()
    if raise_exc is not None:
        client.post.side_effect = raise_exc
    else:
        client.post.return_value = response
    return client


def test_post_returns_result_list_on_success():
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"result": [{"id": "1"}]}
    with patch.object(arcadedb, "_get_client", return_value=_fake_client(resp)):
        assert arcadedb.run_query("MATCH (n) RETURN n") == [{"id": "1"}]


def test_post_reuses_client_across_many_calls():
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"result": []}
    fake = _fake_client(resp)
    with patch.object(arcadedb, "_get_client", return_value=fake):
        for _ in range(50):
            arcadedb.run_command("CREATE (n)")
    assert fake.post.call_count == 50  # all issued through the one client


def test_post_raises_runtime_error_on_non_2xx():
    resp = MagicMock(status_code=500, text="boom")
    with patch.object(arcadedb, "_get_client", return_value=_fake_client(resp)):
        with pytest.raises(RuntimeError):
            arcadedb.run_query("MATCH (n) RETURN n")


def test_post_maps_request_error_to_connection_error():
    exc = httpx.ConnectError("refused")
    with patch.object(arcadedb, "_get_client", return_value=_fake_client(raise_exc=exc)):
        with pytest.raises(ConnectionError):
            arcadedb.run_query("MATCH (n) RETURN n")


# ── No database behind the address (findings item 447) ────────────────────────
#
# The two answers as ArcadeDB 26.10.1 gives them. Neither is about the statement, so each says
# what to do instead of repeating the statement that met it.

NO_DATABASE = {"error": "Database is not available",
               "exception": "com.arcadedb.exception.DatabaseNotAvailableException",
               "detail": "Database 'owlgraph' is not available"}
NOT_LET_IN = {"error": "Security error", "exception": "com.arcadedb.server.security.ServerSecurityException",
              "detail": "User/Password not valid"}


def _answer(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "http://localhost:2480"))


@pytest.fixture
def at_home(monkeypatch):
    for name, value in {"ARCADEDB_URL": "http://localhost:2480", "ARCADEDB_DATABASE": "owlgraph",
                        "ARCADEDB_USERNAME": "root", "ARCADEDB_PASSWORD": "not-to-be-shown"}.items():
        monkeypatch.setattr(arcadedb.settings, name, value)


@pytest.mark.parametrize("ask", [arcadedb.run_query, arcadedb.run_command, arcadedb.run_sql, arcadedb.run_sqlscript])
def test_a_database_nobody_created_is_named_with_the_command_that_creates_it(at_home, ask):
    client = _fake_client(_answer(404, NO_DATABASE))
    with patch.object(arcadedb, "_get_client", return_value=client), \
         pytest.raises(arcadedb.NoDatabase) as refused:
        ask("RETURN 1")
    assert str(refused.value) == ("ArcadeDB at http://localhost:2480 has no database 'owlgraph'. "
                                  "Create it with: python manage.py init-schema --create-database")
    assert client.post.call_count == 1                        # not tried again


@pytest.mark.parametrize("word", ["User/Password not valid", "Too many failed authentication attempts. Try again later."])
def test_a_refused_user_is_named_with_the_servers_word_and_without_the_password(at_home, word):
    client = _fake_client(_answer(403, {**NOT_LET_IN, "detail": word}))
    with patch.object(arcadedb, "_get_client", return_value=client), \
         pytest.raises(arcadedb.NoDatabase) as refused:
        arcadedb.run_query("RETURN 1")
    assert str(refused.value) == ("ArcadeDB at http://localhost:2480 refuses the user 'root' "
                                  f"(ARCADEDB_USERNAME, ARCADEDB_PASSWORD): {word}")


@pytest.mark.parametrize("status, body", [
    (404, {"error": "Not Found"}),
    (403, {"error": "Forbidden", "exception": "com.arcadedb.exception.SomethingElse"}),
    (500, {**NO_DATABASE, "detail": "a statement that speaks of a DatabaseNotAvailableException"}),
])
def test_any_other_answer_stays_the_statements_own_error(at_home, status, body):
    with patch.object(arcadedb, "_get_client", return_value=_fake_client(_answer(status, body))), \
         pytest.raises(RuntimeError) as failed:
        arcadedb.run_query("RETURN 1")
    assert not isinstance(failed.value, arcadedb.NoDatabase)


class TestCreateDatabase:
    def _client(self, exists, created=None):
        client = _fake_client(created or _answer(200, {"result": "ok"}))
        client.get.return_value = exists
        return client

    def _create(self, client):
        with patch.object(arcadedb, "_get_client", return_value=client):
            return arcadedb.create_database()

    def test_one_that_is_there_is_left_alone(self, at_home):
        client = self._client(_answer(200, {"result": True}))
        assert self._create(client) is False
        client.get.assert_called_once_with("http://localhost:2480/api/v1/exists/owlgraph")
        client.post.assert_not_called()

    def test_a_missing_one_is_created(self, at_home):
        client = self._client(_answer(200, {"result": False}))
        assert self._create(client) is True
        client.post.assert_called_once_with("http://localhost:2480/api/v1/server",
                                            json={"command": "create database owlgraph"})

    def test_a_refused_user_creates_nothing(self, at_home):
        client = self._client(_answer(403, NOT_LET_IN))
        with pytest.raises(arcadedb.NoDatabase, match="refuses the user 'root'"):
            self._create(client)
        client.post.assert_not_called()

    def test_a_server_that_will_not_is_quoted(self, at_home):
        client = self._client(_answer(200, {"result": False}), _answer(400, {"error": "Invalid database name"}))
        with pytest.raises(RuntimeError, match="did not create the database 'owlgraph'.*Invalid database name"):
            self._create(client)

    def test_nobody_listening_is_a_connection_error(self, at_home):
        client = self._client(None)
        client.get.side_effect = httpx.ConnectError("refused")
        with pytest.raises(ConnectionError, match="ArcadeDB unreachable"):
            self._create(client)


def test_explain_sql_returns_the_plan_text_not_the_empty_result():
    """EXPLAIN answers with an empty `result` and the plan under `explain`;
    the plain helpers drop it, this one is for tests that pin a query to its
    index (`FETCH FROM INDEX` vs `FETCH FROM TYPE`)."""
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"result": [], "explain": "+ FETCH FROM INDEX Entity[id] ()\n  id > ''"}
    fake = _fake_client(resp)
    with patch.object(arcadedb, "_get_client", return_value=fake):
        plan = arcadedb.explain_sql("SELECT id FROM Entity WHERE id > '' ORDER BY id")
    assert plan.startswith("+ FETCH FROM INDEX")
    body = fake.post.call_args.kwargs["json"]
    assert body["language"] == "sql"
    assert body["command"].startswith("EXPLAIN SELECT id FROM Entity")


def test_a_response_without_a_result_key_is_an_empty_list():
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"user": "root"}
    with patch.object(arcadedb, "_get_client", return_value=_fake_client(resp)):
        assert arcadedb.run_sql("CREATE VERTEX TYPE X") == []
