"""Whose address a limit counts by, and the counter in memory (app/callers.py)."""
import logging

import pytest
from fastapi import HTTPException, Request

from app import callers
from app.config import Settings, settings


def _request(peer="192.0.2.7", **headers) -> Request:
    return Request({"type": "http", "client": (peer, 1234) if peer else None,
                    "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]})


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch):
    monkeypatch.setattr(callers, "_header_missed", False)
    monkeypatch.setattr(settings, "RENDER", False)
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "")


# ── The address ───────────────────────────────────────────────────────────────

def test_the_connection_says_who_is_asking_and_no_header_of_the_caller():
    asked = _request(x_forwarded_for="203.0.113.1", cf_connecting_ip="203.0.113.2", forwarded="for=203.0.113.3")
    assert callers.client_address(asked) == "192.0.2.7"


def test_the_header_the_proxy_writes_is_believed_where_it_is_named(monkeypatch):
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "X-Visitor")
    asked = _request(x_visitor="198.51.100.9", x_forwarded_for="203.0.113.1")
    assert callers.client_address(asked) == "198.51.100.9"


def test_render_names_its_own(monkeypatch):
    monkeypatch.setattr(settings, "RENDER", True)
    asked = _request(peer="203.0.113.1", x_forwarded_for="203.0.113.1, 198.51.100.9", cf_connecting_ip="198.51.100.9")
    assert callers.client_address(asked) == "198.51.100.9"


def test_a_header_set_by_hand_goes_before_renders():
    env = {"ARCADEDB_URL": "x", "ARCADEDB_USERNAME": "x", "ARCADEDB_PASSWORD": "x", "SECRET_KEY": "k" * 32}
    assert Settings(**env, RENDER=True, CLIENT_IP_HEADER="X-Visitor").client_ip_header == "X-Visitor"
    assert Settings(**env, RENDER=True, CLIENT_IP_HEADER="").client_ip_header == "CF-Connecting-IP"
    assert Settings(**env, RENDER=False, CLIENT_IP_HEADER="").client_ip_header == ""


def test_without_the_header_the_connection_counts_and_the_log_says_so_once(monkeypatch, caplog):
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "X-Visitor")
    with caplog.at_level(logging.WARNING, logger="app.callers"):
        assert [callers.client_address(_request()) for _ in range(3)] == ["192.0.2.7"] * 3
    assert len(caplog.records) == 1 and "X-Visitor" in caplog.text


@pytest.mark.parametrize("stated, counted", [
    ("192.0.2.7", "192.0.2.7"),
    (" 192.0.2.7 ", "192.0.2.7"),
    ("::ffff:192.0.2.7", "192.0.2.7"),                    # the same caller, written as IPv6
    ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),        # one connection has all of these
    ("2001:db8:1:2:ffff::1", "2001:db8:1:2::/64"),
    ("2001:db8:1:3::1", "2001:db8:1:3::/64"),
    ("testclient", callers.UNKNOWN), ("", callers.UNKNOWN),
])
def test_one_caller_is_one_address(stated, counted):
    assert callers.client_address(_request(peer=stated)) == counted


def test_a_request_without_a_connection_is_counted_too():
    assert callers.client_address(_request(peer=None)) == callers.UNKNOWN


def test_a_fingerprint_needs_the_secret(monkeypatch):
    before = callers.fingerprint("192.0.2.7")
    assert before == callers.fingerprint("192.0.2.7") != callers.fingerprint("192.0.2.8")
    monkeypatch.setattr(settings, "SECRET_KEY", "another-key-of-thirty-two-letters")
    assert callers.fingerprint("192.0.2.7") != before


# ── The counter in memory ─────────────────────────────────────────────────────

@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1_000_000.0
    monkeypatch.setattr(callers.time, "time", lambda: Clock.now)
    return Clock


def _takes(limit, key="k", most=2) -> bool:
    try:
        limit.take(key, most)
        return True
    except HTTPException as refused:
        assert (refused.status_code, refused.detail) == (429, "Enough.")
        return False


def test_each_key_has_its_own_number_and_gets_it_back_with_time(clock):
    limit = callers.MemoryLimit(window=60, refusal="Enough.")
    assert _takes(limit)
    clock.now += 40
    assert _takes(limit) and not _takes(limit)
    assert _takes(limit, "another")
    clock.now += 21                                      # the first is over a minute old, the second is not
    assert _takes(limit) and not _takes(limit)


def test_who_does_not_come_back_is_not_kept_in_memory(clock):
    limit = callers.MemoryLimit(window=60, refusal="Enough.")
    for i in range(500):
        assert _takes(limit, f"passer-by {i}")
    clock.now += 61
    assert _takes(limit, "the next one")
    assert set(limit._calls) == {"the next one"}
