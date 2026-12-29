"""The pause between two requests to one source is shared by all who ask it.

`source_pauses` (conftest.py) gives the pauses a clock of their own: it moves when one of them
sleeps, and lists what was slept.
"""
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.config import settings
from app.scraper import geocode, open_corporates, pace, sec_client, wikidata


def test_requests_go_one_pause_apart(source_pauses):
    p = pace.Pace()
    for _ in range(3):
        p.wait(0.5)
    assert source_pauses == [0.5, 0.5]


def test_one_that_comes_late_does_not_wait(source_pauses, monkeypatch):
    p = pace.Pace()
    p.wait(0.5)
    later = pace.monotonic() + 0.5
    monkeypatch.setattr(pace, "monotonic", lambda: later)
    p.wait(0.5)
    assert source_pauses == []


def test_the_time_nobody_asked_is_not_saved_up(source_pauses, monkeypatch):
    p = pace.Pace()
    p.wait(0.5)
    later = pace.monotonic() + 100
    monkeypatch.setattr(pace, "monotonic", lambda: later)
    p.wait(0.5)
    p.wait(0.5)
    assert source_pauses == [0.5]


def test_all_who_ask_at_one_moment_get_moments_of_their_own(monkeypatch):
    """Twenty at once, on a clock that stands still: each sleeps until another moment."""
    from concurrent.futures import ThreadPoolExecutor
    slept = []
    monkeypatch.setattr(pace, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(pace, "sleep", lambda s: slept.append(round(s, 6)))
    p = pace.Pace()
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(lambda _: p.wait(0.1), range(20)))
    assert sorted(slept) == [round(0.1 * n, 6) for n in range(1, 20)]


def _ok(url="https://example.test"):
    return httpx.Response(200, json={"results": {}}, request=httpx.Request("GET", url))


def _sec():
    with patch.object(sec_client, "_get_client", return_value=MagicMock(get=lambda *a, **k: _ok())), \
         patch("time.sleep"):
        sec_client._get("https://data.sec.gov/x.json")


def _wikidata():
    with patch("httpx.get", return_value=_ok()), patch("time.sleep"):
        wikidata._wd_get(wikidata.WIKIDATA_API, {}, 5)


def _open_corporates():
    with patch("httpx.get", return_value=_ok()), patch("time.sleep"):
        open_corporates._get("/companies/search")


@pytest.mark.parametrize("ask, pause", [
    (_sec, sec_client.REQUEST_DELAY),
    (_wikidata, wikidata.REQUEST_DELAY),
    (_open_corporates, open_corporates.REQUEST_DELAY),
    (geocode._throttle, 1.0),
], ids=["sec", "wikidata", "open_corporates", "geocode"])
def test_two_look_ups_share_the_pause_of_their_source(ask, pause, source_pauses, monkeypatch):
    monkeypatch.setattr(settings, "GEOCODING_MIN_INTERVAL", 1.0)
    monkeypatch.setattr(pace, "monotonic", lambda at=pace.monotonic(): at)
    ask()
    ask()                       # the second look-up's, at the same moment
    assert source_pauses == [pause]


@pytest.mark.parametrize("first", [
    httpx.ReadTimeout("slow"), httpx.Response(503, request=httpx.Request("GET", "https://example.test"))],
    ids=["no answer", "not now"])
def test_a_request_asked_again_waits_its_turn_as_well(first, source_pauses, monkeypatch):
    monkeypatch.setattr(pace, "monotonic", lambda at=pace.monotonic(): at)
    get = MagicMock(side_effect=[first, _ok()])
    with patch.object(sec_client, "_get_client", return_value=MagicMock(get=get)), patch("time.sleep"):
        sec_client._get("https://data.sec.gov/x.json")
    assert get.call_count == 2 and source_pauses == [sec_client.REQUEST_DELAY]
