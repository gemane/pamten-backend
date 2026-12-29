"""How many wrong passwords, wrong codes and mails one may have: counted in the database.

The counts live in ArcadeDB's `RateLimit` type, so neither a restart nor a deploy gives
somebody who guesses a fresh start. (A limit that may start afresh is a
`callers.MemoryLimit`.)

`take` counts an attempt BEFORE it is answered, and refuses it with a 429 when the key has
used up its number. Counted afterwards, a hundred guesses sent at once would all be let
through before the first is written down. Whoever gets it right is forgotten (`clear`).

Progressive lockout
-------------------
A plain sliding window lets a patient attacker use the limit up again every window, for ever.
So a key that has used it up is locked, longer each time:

  1st time: 15 min  (as long as the window; little harm for somebody who mistyped)
  2nd time: 1 hour
  3rd time: 4 hours
  from the 4th on: 24 hours

`escalate=False` leaves the lock out, for a number that strangers can use up for somebody
else: that one opens again as soon as the window has room.

What is kept, and for how long
------------------------------
A row's key says in words what is counted, and whose it is only as a keyed hash (`key`), so
no row tells which address tried which account. `forget_old` deletes a row a day after its
last attempt or the end of its lock: two days after the last attempt at the latest. The app
calls it every hour (app/main.py).

Fail-open policy
----------------
Every database call is wrapped in a broad `except`. If ArcadeDB cannot be reached, the limit
logs a warning and lets the call through rather than locking everybody out. The sign-in
itself asks the same database, so nobody gains by it.
"""
from __future__ import annotations

import logging
import threading
import time

from fastapi import HTTPException

from app.callers import TOO_MANY, fingerprint
from app.db.arcadedb import run_sql

log = logging.getLogger(__name__)

# Lockout durations by how often the key was locked before (the last one for all after it).
_LOCKOUT_DURATIONS: tuple[int, ...] = (
    15 * 60,       # 1st time: 15 min
    60 * 60,       # 2nd time: 1 hour
    4 * 60 * 60,   # 3rd time: 4 hours
    24 * 60 * 60,  # 4th time and on: 24 hours
)

#: How long a row outlives its last attempt or its lock. While it is there, the next lock is
#: longer than the last one. No window may be longer than this.
_KEEP = 24 * 60 * 60

# Two attempts under one key must not both read the count before either writes it. One process
# serves the API, so a lock in it is enough; several, so that keys do not wait for each other.
_locks = [threading.Lock() for _ in range(64)]


def key(kind: str, *whose: str) -> str:
    """The key of a row: `kind` as it is, each of `whose` (an email, an address, a user's id)
    as a keyed hash."""
    return ":".join([kind, *(fingerprint(w) for w in whose)])


def _load(row_key: str, since: float) -> tuple[list[float], float, int]:
    """(the attempts after `since`, locked until, how often locked before) of a key; nothing
    of all that for a new key, or when the database does not answer."""
    try:
        rows = run_sql(
            "SELECT timestamps, lockout_until, lockout_count FROM RateLimit WHERE key = :k",
            {"k": row_key},
        )
    except Exception as exc:  # noqa: BLE001 — fail open
        log.warning("rate_limit load error (key=%s): %s", row_key, exc)
        rows = []
    row = rows[0] if rows else {}
    return ([float(t) for t in row.get("timestamps") or [] if float(t) > since],
            float(row.get("lockout_until") or 0), int(row.get("lockout_count") or 0))


def _save(row_key: str, attempts: list[float], locked_until: float, times_locked: int) -> None:
    try:
        run_sql(
            "UPDATE RateLimit SET key = :k, timestamps = :ts, lockout_until = :lu, "
            "lockout_count = :lc, expires_at = :exp UPSERT WHERE key = :k",
            {"k": row_key, "ts": attempts, "lu": locked_until, "lc": times_locked,
             "exp": max(locked_until, time.time()) + _KEEP},
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("rate_limit save error (key=%s): %s", row_key, exc)


def take(row_key: str, limit: int, window: int, *, escalate: bool = True) -> None:
    """Count one attempt under `row_key`, or refuse it (HTTP 429): when the key is locked, or
    has had `limit` attempts within `window` seconds, which locks it."""
    with _locks[hash(row_key) % len(_locks)]:
        now = time.time()
        attempts, locked_until, times_locked = _load(row_key, now - window)
        if locked_until <= now and len(attempts) < limit:
            _save(row_key, [*attempts, now], locked_until, times_locked)
            return
        if locked_until <= now and escalate:
            duration = _LOCKOUT_DURATIONS[min(times_locked, len(_LOCKOUT_DURATIONS) - 1)]
            _save(row_key, attempts, now + duration, times_locked + 1)
    raise HTTPException(status_code=429, detail=TOO_MANY)


def clear(row_key: str) -> None:
    """Forget a key: whoever got it right starts afresh, the lockouts included."""
    _delete("key = :k", {"k": row_key})


def clear_all(kind: str, whose: str) -> None:
    """Forget what is counted of `kind` for `whose`, together with whatever address."""
    _delete("key = :k OR key LIKE :below", {"k": key(kind, whose), "below": key(kind, whose) + ":%"})


def forget_old() -> None:
    """Delete the rows whose time is over (and those written before a row had one)."""
    _delete("expires_at < :now OR expires_at IS NULL", {"now": time.time()})


def _delete(where: str, params: dict) -> None:
    try:
        run_sql(f"DELETE FROM RateLimit WHERE {where}", params)
    except Exception as exc:  # noqa: BLE001 — a counter left over must not stop anything
        log.warning("rate_limit delete error (%s): %s", where, exc)
