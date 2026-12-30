"""What the log says about a request: which route, how it went, how long it took. Who asked,
and for whom, stands in no line, neither in the app's nor in the server's own."""
import http.client
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import settings
from app.main import app

BACKEND = Path(__file__).resolve().parent.parent


@pytest.fixture
def counted(monkeypatch):
    """The keys of the statistics, which are switched on."""
    keys = []
    monkeypatch.setattr(settings, "ANALYTICS_ENABLED", True)
    monkeypatch.setattr(main, "_count_request", lambda *a: keys.append(a[:3]))
    return keys


def _ask(port: int, method: str, path: str) -> int:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request(method, path, headers={"User-Agent": "secret-browser", "X-Forwarded-For": "203.0.113.9"})
        return conn.getresponse().status
    finally:
        conn.close()


def test_a_started_server_writes_neither_who_asked_nor_for_what(tmp_path):
    """The server that runs in production writes a line of its own for each request, with the
    caller's address and the whole URL. It sets its loggers up before it reads the app, so
    only a started one shows that the line is off."""
    out = tmp_path / "server.log"
    env = {**os.environ, "ARCADEDB_URL": "http://127.0.0.1:1", "ANALYTICS_ENABLED": "false", "PYTHONUNBUFFERED": "1"}
    with out.open("w") as log:
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "0", "--lifespan", "off"],
            cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 60
        while not (up := re.search(r"running on http://127\.0\.0\.1:(\d+)", out.read_text())):
            assert server.poll() is None and time.monotonic() < deadline, out.read_text()
            time.sleep(0.1)
        port = int(up[1])
        assert _ask(port, "GET", "/v1/app-version?q=secret-query") == 200
        assert _ask(port, "GET", "/v1/entities/by-country/secret-country?limit=0") == 422
        assert _ask(port, "GET", "/secret-page") == 404
        assert _ask(port, "SECRETVERB", "/v1/app-version") == 405
    finally:
        server.terminate()
        server.wait(timeout=30)
    said = out.read_text()
    lines = re.findall(r" INFO app\.requests: (.+?) \d+ ms$", said, re.M)
    assert lines == ["GET /app-version 200", "GET /entities/by-country/{country} 422", "GET unrouted 404",
                     "OTHER /app-version 405"]
    assert "secret" not in said.lower() and "203.0.113.9" not in said
    assert re.findall(r"127\.0\.0\.1:\d+", said) == [f"127.0.0.1:{port}"]         # its own, where it listens


def test_a_line_and_a_count_name_the_route(counted, caplog):
    with caplog.at_level(logging.INFO, logger="app.requests"):
        TestClient(app).get("/v1/entities/by-country/secret-country", params={"limit": 0})
    assert [r.getMessage().rsplit(" ", 2)[0] for r in caplog.records if r.name == "app.requests"] == [
        "GET /entities/by-country/{country} 422"]
    assert counted == [("GET", "/entities/by-country/{country}", 422)]


def test_an_invented_method_is_one_key_whatever_it_is_called(counted):
    client = TestClient(app)
    for verb in ("ZEBRA", "PROPFIND"):
        client.request(verb, "/v1/app-version")
        client.request(verb, "/nowhere")
    assert counted == [("OTHER", "/app-version", 405), ("OTHER", "unrouted", 404)] * 2


def test_a_request_the_app_fails_at_is_a_500(counted, monkeypatch, caplog):
    """It used to be left out of both: the answer was written further out, after the count."""
    def broken():
        raise RuntimeError("down")
    route = next(r for r in app.routes if getattr(r, "path", "") == "/health")
    monkeypatch.setattr(route.dependant, "call", broken)
    with caplog.at_level(logging.INFO, logger="app.requests"):
        assert TestClient(app, raise_server_exceptions=False).get("/health").status_code == 500
    assert counted == [("GET", "/health", 500)]
    assert "GET /health 500" in caplog.text


def test_the_line_is_written_with_the_statistics_off(monkeypatch, caplog):
    monkeypatch.setattr(settings, "ANALYTICS_ENABLED", False)
    monkeypatch.setattr(main, "_count_request", lambda *a: pytest.fail("counted"))
    with caplog.at_level(logging.INFO, logger="app.requests"):
        TestClient(app).get("/nowhere")
    assert "GET unrouted 404" in caplog.text
