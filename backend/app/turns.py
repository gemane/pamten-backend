"""Large answers, a few at a time.

Most answers are a few kilobytes. A company's page, the tree below it and its spreadsheet are
put together in memory, for the largest groups from thousands of companies, and take tens of
megabytes each while that lasts. As many at once as the server has threads would need more
memory than a small server has, and none of them would be done sooner, since they share one
processor. So a few are built at a time and the others wait for their turn.
"""
import asyncio
import time
from collections import Counter
from typing import AsyncIterator

from fastapi import Depends, HTTPException, Request

from app.callers import client_address

BUSY = "Many large answers are being put together. Try again in a moment."
RETRY_AFTER = 10                   # seconds, what a refused caller is told
_LOOK_AGAIN = 0.05                 # seconds between two looks at the line


class Turns:
    """`at_once` answers at the same time, `each` of them for one caller, so that nobody has
    every turn. Who comes later waits in line, for `patience` seconds at most. Of the `line`
    places one caller gets half. Beyond that the answer is 503 with a Retry-After.

    A dependency with the scope "function": the turn ends when the answer is written, not when
    a slow connection has fetched it. Waiting takes no thread, and who has gone meanwhile gives
    up the place.

    Counted on this process's event loop, so without a lock; a second worker has its own turns.
    """

    def __init__(self, at_once: int, each: int, line: int, patience: float):
        self.at_once, self.each, self.line, self.patience = at_once, each, line, patience
        self._building: Counter[str] = Counter()
        self._line: dict[object, str] = {}          # who waits, in the order they came

    async def __call__(self, request: Request) -> AsyncIterator[None]:
        who = client_address(request)
        await self._wait(who, request)
        try:
            yield
        finally:
            self._building[who] -= 1
            if not self._building[who]:             # an address that never comes back would stay
                del self._building[who]

    async def _wait(self, who: str, request: Request) -> None:
        if len(self._line) >= self.line or list(self._line.values()).count(who) >= self.line // 2:
            raise _busy()
        place, until, hangs_up = object(), time.monotonic() + self.patience, None
        self._line[place] = who
        try:
            while self._next() is not place:
                hangs_up = hangs_up or asyncio.create_task(_hangs_up(request))
                await asyncio.wait({hangs_up}, timeout=_LOOK_AGAIN)
                if hangs_up.done():
                    hangs_up.result()               # a body that is too large is answered as such
                if hangs_up.done() or time.monotonic() >= until:
                    raise _busy()
            self._building[who] += 1
        finally:
            del self._line[place]
            if hangs_up:
                hangs_up.cancel()

    def _next(self) -> object | None:
        """The first in line whose caller has not its share already."""
        if self._building.total() >= self.at_once:
            return None
        return next((place for place, who in self._line.items() if self._building[who] < self.each), None)


async def _hangs_up(request: Request) -> None:
    """Ends when the caller closes the connection. Not `request.is_disconnected()`: it does not
    wait for the message, and behind a middleware made with `@app.middleware` it never gets it."""
    while (await request.receive())["type"] != "http.disconnect":
        pass


def _busy() -> HTTPException:
    return HTTPException(status_code=503, detail=BUSY, headers={"Retry-After": str(RETRY_AFTER)})


#: The turns of a company's page, its tree and its spreadsheet
large_answers = Turns(at_once=4, each=2, line=40, patience=20)

#: What such a route has among its `dependencies`
LARGE_ANSWER = Depends(large_answers, scope="function")
