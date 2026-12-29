"""The counter of sign-ins, codes and mails (app/auth/rate_limit.py), on the in-memory table of
conftest's ``rate_limit_rows``. Its statements meet a real database in
``tests/integration/test_rate_limit_it.py``."""
import threading
import time

import pytest
from fastapi import HTTPException

from app.auth import rate_limit

LIMIT, WINDOW = 5, 15 * 60


def _passes(row_key="k", **kw) -> bool:
    try:
        rate_limit.take(row_key, LIMIT, WINDOW, **kw)
        return True
    except HTTPException as refused:
        assert refused.status_code == 429
        return False


def _row(ages=(), locked_for=0.0, times_locked=0):
    now = time.time()
    return {"timestamps": [now - a for a in ages], "lockout_until": now + locked_for if locked_for else 0.0,
            "lockout_count": times_locked, "expires_at": now + 1000}


# ── The window ────────────────────────────────────────────────────────────────

def test_the_limit_is_let_through_and_the_next_one_refused():
    assert [_passes() for _ in range(LIMIT + 1)] == [True] * LIMIT + [False]


def test_an_attempt_older_than_the_window_does_not_count(rate_limit_rows):
    rate_limit_rows["k"] = _row(ages=[WINDOW + i for i in range(1, 6)])
    assert _passes()
    assert len(rate_limit_rows["k"]["timestamps"]) == 1


def test_what_one_key_has_used_up_does_not_count_for_another():
    """A new key began with a list that all new keys shared: five people who mistyped once
    each locked out everybody who came after them (2026-12-29)."""
    for i in range(LIMIT):
        assert _passes(f"visitor {i}")
    assert _passes("somebody else")


def test_attempts_sent_at_once_are_counted_one_after_the_other(rate_limit_rows, monkeypatch):
    """Read by all before the first is written down, any number of guesses would pass."""
    answer = rate_limit.run_sql

    def slow_to_answer(sql, params):
        rows = answer(sql, params)
        time.sleep(0.01)
        return rows

    monkeypatch.setattr(rate_limit, "run_sql", slow_to_answer)
    passed = []
    guesses = [threading.Thread(target=lambda: passed.append(_passes())) for _ in range(20)]
    for g in guesses:
        g.start()
    for g in guesses:
        g.join()
    assert sorted(passed) == [False] * (20 - LIMIT) + [True] * LIMIT


# ── The lock ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("times_locked, seconds", [(0, 15 * 60), (1, 3600), (2, 4 * 3600), (3, 86400), (10, 86400)])
def test_a_key_that_used_its_window_up_is_locked_longer_each_time(rate_limit_rows, times_locked, seconds):
    rate_limit_rows["k"] = _row(ages=range(LIMIT), times_locked=times_locked)
    assert not _passes()
    assert rate_limit_rows["k"]["lockout_count"] == times_locked + 1
    assert rate_limit_rows["k"]["lockout_until"] == pytest.approx(time.time() + seconds, abs=5)


def test_a_locked_key_is_refused_and_its_lock_grows_no_longer(rate_limit_rows):
    rate_limit_rows["k"] = before = _row(locked_for=3600, times_locked=2)
    assert not _passes()
    assert rate_limit_rows["k"] == before


def test_after_the_lock_there_is_a_fresh_window(rate_limit_rows):
    rate_limit_rows["k"] = _row(locked_for=-1, times_locked=2)
    assert _passes()
    assert rate_limit_rows["k"]["lockout_count"] == 2      # the next lock is still a longer one


def test_a_limit_that_strangers_can_use_up_does_not_lock(rate_limit_rows):
    rate_limit_rows["k"] = _row(ages=[10, 20, 30, 40, WINDOW - 5])
    assert not _passes(escalate=False)
    assert rate_limit_rows["k"]["lockout_until"] == 0
    rate_limit_rows["k"]["timestamps"][-1] -= 10           # the oldest leaves the window
    assert _passes(escalate=False)


# ── What is kept ──────────────────────────────────────────────────────────────

def test_a_key_names_nobody():
    k = rate_limit.key("login", "jane@example.com", "192.0.2.7")
    kind, email, address = k.split(":")
    assert kind == "login" and len(email) == len(address) == 32
    assert "jane" not in k and "192.0" not in k
    assert k.startswith(rate_limit.key("login", "jane@example.com"))
    assert k != rate_limit.key("login", "jim@example.com", "192.0.2.7")


def test_a_row_is_kept_for_a_day_after_the_attempt_or_the_lock(rate_limit_rows):
    _passes("tried once")
    rate_limit_rows["locked"] = _row(ages=range(LIMIT), times_locked=3)
    _passes("locked")
    day = 24 * 3600
    assert rate_limit_rows["tried once"]["expires_at"] == pytest.approx(time.time() + day, abs=5)
    assert rate_limit_rows["locked"]["expires_at"] == pytest.approx(time.time() + 2 * day, abs=5)


def test_what_is_over_is_forgotten_and_the_rest_stays(rate_limit_rows):
    rate_limit_rows.update(over=_row() | {"expires_at": time.time() - 1}, valid=_row())
    rate_limit.forget_old()
    assert set(rate_limit_rows) == {"valid"}


def test_whoever_got_it_right_is_forgotten(rate_limit_rows):
    rate_limit_rows.update(k=_row(ages=range(LIMIT), locked_for=60, times_locked=3), other=_row())
    rate_limit.clear("k")
    assert set(rate_limit_rows) == {"other"}


def test_all_that_is_counted_for_one_email_is_forgotten_together(rate_limit_rows):
    jane, jim = "jane@example.com", "jim@example.com"
    for k in (("login", jane), ("login", jane, "192.0.2.7"), ("login", jane, "192.0.2.8")):
        _passes(rate_limit.key(*k))
    others = {rate_limit.key("login", jim, "192.0.2.7"), rate_limit.key("mail", jane)}
    for k in others:
        _passes(k)
    rate_limit.clear_all("login", jane)
    assert set(rate_limit_rows) == others


def test_a_database_that_does_not_answer_locks_nobody_out(monkeypatch):
    def down(*_a, **_kw):
        raise ConnectionError("no database")

    monkeypatch.setattr(rate_limit, "run_sql", down)
    assert all(_passes() for _ in range(LIMIT + 3))
    rate_limit.clear("k")
    rate_limit.forget_old()
