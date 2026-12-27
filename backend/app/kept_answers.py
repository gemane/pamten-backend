"""Answers that read the whole graph, kept for as long as they were dear.

The map asks how many companies each country has, and the app asks it again at
every start for its list of countries: a count over every company. On dev's
12,000 that takes 8 ms and nothing is kept, so a scrape shows at once. On a
graph of 262,000 companies it takes 60 ms; on the full registers' 14 million it
would be some 3 s, for each visitor who opens the map (findings item 413).

The rule needs no setting and no clock of its own: an answer worked out within
`AT_ONCE` is never kept, a slower one for `TIMES_KEPT` times as long as it took.
Counting then takes one hundredth of the time at most, whatever the graph's
size. When an answer has aged, the next request still gets it, and one thread
beside it works out the new one; only the very first has to wait.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Hashable

log = logging.getLogger(__name__)

#: seconds: an answer worked out within this is never kept
AT_ONCE = 0.05
#: a slower one is kept this many times as long as it took
TIMES_KEPT = 100

_lock = threading.Lock()                                    # for the two below
_kept: dict[Hashable, tuple[Any, float]] = {}               # key → (answer, the moment it has aged)
_turns: dict[Hashable, threading.Lock] = {}                 # key → held by whoever is working it out


def _work_out(key: Hashable, compute: Callable[[], Any]) -> Any:
    began = time.monotonic()
    answer = compute()
    took = time.monotonic() - began
    with _lock:
        if took > AT_ONCE:
            _kept[key] = (answer, time.monotonic() + TIMES_KEPT * took)
        else:
            _kept.pop(key, None)
    return answer


def _anew(key: Hashable, compute: Callable[[], Any], turn: threading.Lock) -> None:
    try:
        _work_out(key, compute)
    except Exception as exc:  # noqa: BLE001 — the aged answer stays, the next request tries again
        log.warning("could not work out %s anew: %s", key, exc)
    finally:
        turn.release()


def kept(key: Hashable, compute: Callable[[], Any]) -> Any:
    """The answer kept under ``key``, or ``compute()``'s. The caller must not
    change what it gets: the next one gets the same object. The keys must be
    few — a value a caller may choose freely does not belong in one."""
    with _lock:
        answer, aged_at = _kept.get(key, (None, None))
        turn = _turns.setdefault(key, threading.Lock())
    if aged_at is None:
        with turn:                                          # the first asks the database, those beside it wait for it
            with _lock:
                if key in _kept:
                    return _kept[key][0]
            return _work_out(key, compute)
    if time.monotonic() >= aged_at and turn.acquire(blocking=False):
        threading.Thread(target=_anew, args=(key, compute, turn), daemon=True).start()
    return answer


def forget() -> None:
    """Drop every kept answer (a test that changes databases)."""
    with _lock:
        _kept.clear()
        _turns.clear()
