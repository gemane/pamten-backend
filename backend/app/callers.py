"""Who is asking, and how often: the address a limit counts by, and a counter in memory.

Behind a proxy the connection's address is the proxy's, and the visitor's own stands in a
header. A header is worth what the proxy makes of it: `X-Forwarded-For` is a list each proxy
adds to, so its first entry can be whatever the caller put there. `client_address` is the one
place that decides which address counts, and every limit asks it.
"""
import hashlib
import ipaddress
import logging
import time
from threading import Lock

from fastapi import HTTPException, Request

from app.config import settings

log = logging.getLogger(__name__)

TOO_MANY = "Too many requests. Try again later."

#: One name for all who come without an address that can be read
UNKNOWN = "unknown"

_header_missed = False


def client_address(request: Request) -> str:
    """The address `request` came from, as far as this deployment can vouch for it.

    `settings.client_ip_header` names the header that the proxy in front writes itself.
    Without one it is the connection's address, which uvicorn takes from `X-Forwarded-For`
    for the proxies `FORWARDED_ALLOW_IPS` names (deploy/docker-compose.yml).
    """
    global _header_missed
    header = settings.client_ip_header
    stated = request.headers.get(header) if header else None
    if header and stated is None and not _header_missed:
        _header_missed = True
        log.warning("a request came without %s: its limits count the connection's address "
                    "(CLIENT_IP_HEADER)", header)
    if stated is None:
        stated = request.client.host if request.client else ""
    return _one_caller(stated)


def _one_caller(text: str) -> str:
    """The address in one spelling. Who has IPv6 is given a whole /64 and may send every
    request from another address of it, so the network is what counts."""
    try:
        address = ipaddress.ip_address(text.strip())
    except ValueError:
        return UNKNOWN
    if address.version == 4:
        return str(address)
    if address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(address), 64), strict=False))


def fingerprint(text: str) -> str:
    """What is kept in place of an address or an email: a hash that nobody can compare with a
    list of addresses without `SECRET_KEY`."""
    return hashlib.sha256(f"{settings.SECRET_KEY}:{text}".encode()).hexdigest()[:32]


class MemoryLimit:
    """So many calls under one key within `window` seconds, counted in this process's memory.

    For the limits that may start afresh with a restart. What must outlive one, the wrong
    passwords and codes, is counted in the database (`app/auth/rate_limit.py`).
    """

    def __init__(self, window: int, refusal: str = TOO_MANY):
        self.window = window
        self.refusal = refusal
        self._lock = Lock()
        self._calls: dict[str, list[float]] = {}
        self._swept = 0.0

    def take(self, key: str, limit: int) -> None:
        """Count one call, or refuse it (HTTP 429) when `key` has had its `limit`."""
        if not self.allows(key, limit):
            raise HTTPException(status_code=429, detail=self.refusal)

    def allows(self, key: str, limit: int) -> bool:
        """Count one call, unless `key` has had its `limit`: whether it was counted."""
        now = time.time()
        since = now - self.window
        with self._lock:
            if self._swept < since:         # those who never came back would stay for ever
                self._calls = {k: calls for k, calls in self._calls.items() if calls[-1] > since}
                self._swept = now
            calls = [t for t in self._calls.get(key, ()) if t > since]
            if len(calls) >= limit:
                return False
            self._calls[key] = [*calls, now]
            return True
