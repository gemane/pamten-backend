"""The pause between two requests to one source, for all who ask it at the same time.

A source counts what comes from our address, not from one of our threads. Each look-up slept
between its own requests, so several at once asked several times as fast; the SEC allows ten
requests a second and then shuts an address out.
"""
import threading
from time import monotonic, sleep


class Pace:
    """Lets one request go every so many seconds, from however many threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self, interval: float) -> None:
        """Take the next free moment and sleep until it comes. The one after it is `interval`
        seconds later."""
        with self._lock:
            now = monotonic()
            mine = max(now, self._next)
            self._next = mine + interval
        if mine > now:
            sleep(mine - now)
