"""Real-ArcadeDB tests for the counter of sign-ins, codes and mails (app/auth/rate_limit.py).

``tests/test_rate_limit.py`` proves the counting on a table in memory that takes any
statement. Here the statements themselves are covered: the UPSERT by the UNIQUE key, the
LIKE, the comparison of the day on which a row ends, and a row from before rows had one.
"""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app.auth import rate_limit
from app.db.arcadedb import run_sql

pytestmark = pytest.mark.integration

JANE, JIM = "jane@example.com", "jim@example.com"


def _passes(row_key, limit=5, **kw) -> bool:
    try:
        rate_limit.take(row_key, limit, 900, **kw)
        return True
    except HTTPException:
        return False


def _keys() -> set[str]:
    return {r["key"] for r in run_sql("SELECT key FROM RateLimit")}


def test_the_count_outlives_the_call_and_ends_in_a_lock(it_db):
    row_key = rate_limit.key("login", JANE, "192.0.2.7")
    assert [_passes(row_key) for _ in range(6)] == [True] * 5 + [False]
    (row,) = run_sql("SELECT FROM RateLimit")
    assert row["key"] == row_key and len(row["timestamps"]) == 5 and row["lockout_count"] == 1
    assert row["lockout_until"] == pytest.approx(time.time() + 900, abs=30)
    assert row["expires_at"] == pytest.approx(row["lockout_until"] + 86400, abs=1)
    assert _passes(rate_limit.key("login", JIM, "192.0.2.7"))


def test_guesses_sent_at_once_are_all_counted(it_db):
    with ThreadPoolExecutor(12) as pool:
        assert sorted(pool.map(_passes, ["k"] * 12)) == [False] * 7 + [True] * 5


def test_one_key_or_all_of_one_email_are_forgotten(it_db):
    here, there = rate_limit.key("login", JANE, "192.0.2.7"), rate_limit.key("login", JANE, "192.0.2.8")
    anywhere, jims = rate_limit.key("login", JANE), rate_limit.key("login", JIM, "192.0.2.7")
    for k in (here, there, anywhere, jims):
        assert _passes(k)
    rate_limit.clear(here)
    assert _keys() == {there, anywhere, jims}
    rate_limit.clear_all("login", JANE)
    assert _keys() == {jims}


def _three_rows() -> None:
    now = time.time()
    for k, ends in (("over", now - 1), ("valid", now + 3600), ("login:192.0.2.7:jane@example.com", None)):
        run_sql("INSERT INTO RateLimit SET key = :k, timestamps = :ts, lockout_until = 0.0, lockout_count = 0"
                + (", expires_at = :e" if ends else ""), {"k": k, "ts": [now], **({"e": ends} if ends else {})})


def test_what_is_over_is_deleted_and_what_never_had_an_end(it_db):
    _three_rows()
    rate_limit.forget_old()
    assert _keys() == {"valid"}


def test_the_app_deletes_it_by_itself(it_db):
    from fastapi.testclient import TestClient

    from app.main import app
    _three_rows()
    with TestClient(app):
        for _ in range(50):
            if _keys() == {"valid"}:
                break
            time.sleep(0.1)
    assert _keys() == {"valid"}
