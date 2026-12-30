"""Large answers are put together a few at a time, and who comes later waits (app/turns.py)."""
import asyncio
import threading
import time
from collections import Counter

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, model_serializer

from app.body_limit import LARGEST_BODY
from app.main import app
from app.turns import BUSY, RETRY_AFTER, Turns, large_answers

ONE, OTHER = "198.51.100.7", "203.0.113.5"


class Desk:
    """An app with one route that has `turns`, and what was going on there at the same time."""

    def __init__(self, turns: Turns, takes: float = 0.05):
        self.turns, self.takes = turns, takes
        self.now, self.most, self.order = Counter(), Counter(), []
        self.app = FastAPI()
        self.app.get("/answer", dependencies=[Depends(turns, scope="function")])(self.answer)

    def answer(self, who: str, fails: int = 0):
        self.order.append(who)
        for key in (who, "all"):
            self.now[key] += 1
            self.most[key] = max(self.most[key], self.now[key])
        time.sleep(self.takes)
        self.now.subtract((who, "all"))
        if fails:
            raise HTTPException(status_code=fails)
        return {}

    async def ask(self, address: str, after: float = 0, **params) -> httpx.Response:
        await asyncio.sleep(after)
        transport = httpx.ASGITransport(self.app, client=(address, 1))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            return await c.get("/answer", params={"who": address, **params})

    def scene(self, *asked) -> list[int]:
        async def all_of_them():
            return await asyncio.gather(*asked)
        self.answers = asyncio.run(all_of_them())
        assert not self.turns._line and not self.turns._building        # nothing stays behind
        return [r.status_code for r in self.answers]


def test_so_many_at_the_same_time_and_the_others_wait():
    desk = Desk(Turns(at_once=2, each=2, line=20, patience=5))
    assert desk.scene(*(desk.ask(f"198.51.100.{i}") for i in range(7))) == [200] * 7
    assert desk.most["all"] == 2


def test_one_caller_does_not_have_every_turn():
    desk = Desk(Turns(at_once=2, each=1, line=20, patience=5))
    assert desk.scene(*(desk.ask(ONE) for _ in range(5)), desk.ask(OTHER, after=0.02)) == [200] * 6
    assert desk.most[ONE] == 1
    assert desk.order[:2] == [ONE, OTHER]           # past the four that were waiting before it


def test_in_the_order_they_came():
    desk = Desk(Turns(at_once=1, each=1, line=20, patience=5))
    callers = [f"198.51.100.{i}" for i in range(5)]
    desk.scene(*(desk.ask(who, after=i * 0.01) for i, who in enumerate(callers)))
    assert desk.order == callers


def test_who_has_waited_long_enough_is_told_to_come_back():
    desk = Desk(Turns(at_once=1, each=1, line=20, patience=0.1), takes=0.4)
    assert desk.scene(desk.ask(ONE), desk.ask(OTHER, after=0.02)) == [200, 503]
    refusal = desk.answers[1]
    assert refusal.json() == {"detail": BUSY} and refusal.headers["Retry-After"] == str(RETRY_AFTER)
    assert desk.order == [ONE]


def test_a_line_has_an_end_and_one_caller_half_of_it():
    desk = Desk(Turns(at_once=1, each=1, line=4, patience=5))
    mine = [desk.ask(ONE, after=i * 0.005) for i in range(5)]
    theirs = [desk.ask(f"203.0.113.{i}", after=0.03 + i * 0.005) for i in range(3)]
    # one is built and two wait; there is room for two others then
    assert desk.scene(*mine, *theirs) == [200, 200, 200, 503, 503, 200, 200, 503]


@pytest.mark.parametrize("fails", [404, 500])
def test_a_turn_ends_with_an_error_too(fails):
    desk = Desk(Turns(at_once=1, each=1, line=4, patience=5))
    assert desk.scene(desk.ask(ONE, fails=fails), desk.ask(OTHER, after=0.02)) == [fails, 200]


# ── in the app ────────────────────────────────────────────────────────────────

EXPORT, TREE, PAGE = ("/v1/export/entity/x", "/v1/relationships/subsidiary-tree/x",
                      "/v1/search/entity/x/full-profile")


def turns_taken() -> int:
    return large_answers._building.total()


@pytest.fixture
def pages(monkeypatch):
    """The three large answers, and how many turns were taken when one was built and when it was written."""
    seen = []

    class Company(BaseModel):
        @model_serializer
        def written(self):
            seen.append(("written", turns_taken()))
            return {"id": "x"}

    def built(answer):
        return lambda *a: seen.append(("built", turns_taken())) or answer
    monkeypatch.setattr("app.routers.export.build_workbook", built(("x.ods", b"")))
    monkeypatch.setattr("app.routers.relationships.subsidiary_tree_of", built({"nodes": [Company()], "truncated": False}))
    monkeypatch.setattr("app.routers.search.of_company", built({"entity": Company()}))
    return seen


@pytest.mark.parametrize("url, seen", [(EXPORT, [("built", 1)]), (TREE, [("built", 1), ("written", 1)]),
                                       (PAGE, [("built", 1), ("written", 1)])], ids=["spreadsheet", "tree", "page"])
def test_a_large_answer_has_its_turn_until_it_is_written(pages, url, seen):
    """And no longer: whoever fetches it slowly would keep the others waiting."""
    caller = Connection(url)
    assert asyncio.run(caller.status()) == 200
    assert pages == seen and caller.turns == [0]


@pytest.mark.parametrize("url", [TREE, PAGE], ids=["tree", "page"])
def test_a_large_answer_is_written_without_a_copy_of_it(client, pages, monkeypatch, url):
    """FastAPI copies an answer value by value, on the event loop, when the route does not say
    what it returns."""
    def copies(*a, **k):
        raise AssertionError("copied value by value")
    monkeypatch.setattr("fastapi.routing.jsonable_encoder", copies)
    assert client.get(url).status_code == 200


class Connection:
    """One request as the server hands it on. `closed` is the caller who has gone."""

    def __init__(self, url: str, body: bytes = b""):
        self.url, self.sent, self.turns, self.closed = url, [], [], asyncio.Event()
        self.left = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive(self):
        if self.left:
            return self.left.pop()
        await self.closed.wait()
        return {"type": "http.disconnect"}

    async def send(self, message):
        self.sent.append(message)
        if message["type"] == "http.response.start":
            self.turns.append(turns_taken())

    async def status(self) -> int:
        await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
                   "path": self.url, "raw_path": self.url.encode(), "root_path": "", "query_string": b"", "headers": [],
                   "client": (ONE, 1), "server": ("testserver", 80)}, self.receive, self.send)
        return self.sent[0]["status"]


def _behind_a_long_one(monkeypatch, second: Connection, then) -> tuple[int, list[str]]:
    """`second` arrives while the only turn is taken; `then(second)` happens while it waits."""
    monkeypatch.setattr(large_answers, "at_once", 1)
    begun, go_on, built = threading.Event(), threading.Event(), []

    def workbook(entity_id, _):
        built.append(entity_id)
        if entity_id == "first":
            begun.set()
            go_on.wait(10)
        return "x.ods", b""
    monkeypatch.setattr("app.routers.export.build_workbook", workbook)

    async def scene():
        first = asyncio.create_task(Connection("/v1/export/entity/first").status())
        await asyncio.to_thread(begun.wait, 10)
        waiting = asyncio.create_task(second.status())
        await asyncio.sleep(0.15)
        then(second)
        try:
            return await asyncio.wait_for(waiting, 5)
        finally:
            assert not large_answers._line
            go_on.set()
            assert await first == 200
    return asyncio.run(scene()), built


def test_who_hangs_up_gives_up_the_place(monkeypatch):
    """Through the whole app: behind the middleware that counts the requests,
    `request.is_disconnected()` said no, and every answer was built for nobody."""
    second = Connection("/v1/export/entity/second")
    assert _behind_a_long_one(monkeypatch, second, lambda c: c.closed.set()) == (503, ["first"])


def test_a_body_that_is_too_large_is_answered_as_such_in_the_line_too(monkeypatch):
    second = Connection("/v1/export/entity/second", body=b"x" * (LARGEST_BODY + 1))
    assert _behind_a_long_one(monkeypatch, second, lambda c: None) == (413, ["first"])
