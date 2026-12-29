"""A request body is refused as soon as it is larger than any the API takes."""
import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException

from app.body_limit import LARGEST_BODY, BodyLimit
from app.main import app

CHUNK = 64 * 1024                       # what uvicorn hands on at a time


class Upload:
    """A body in chunks. `read` is how much of it somebody asked for."""

    def __init__(self, size):
        self.size, self.read = size, 0

    async def __aiter__(self):
        while self.read < self.size:
            part = min(CHUNK, self.size - self.read)
            self.read += part
            yield b"x" * part


def send(body, **headers) -> httpx.Response:
    async def ask():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver") as c:
            return await c.post("/v1/auth/login", content=body,
                                headers={"Content-Type": "application/json", **headers})
    return asyncio.run(ask())


@pytest.mark.parametrize("stated", [True, False], ids=["states its length", "does not"])
def test_a_large_body_is_refused_while_it_arrives(stated):
    body = Upload(100 * 1024 * 1024)
    r = send(body, **({"Content-Length": str(body.size)} if stated else {}))
    assert (r.status_code, r.json()) == (413, {"detail": "The request is too large."})
    assert body.read <= LARGEST_BODY + CHUNK


def test_one_that_just_fits_is_read():
    text = json.dumps({"email": "no address", "password": "x"})
    fits = text + " " * (LARGEST_BODY - len(text))
    assert send(fits.encode()).status_code == 422           # read, and answered by what it says
    assert send(fits.encode() + b" ").status_code == 413


def test_the_refusal_is_an_answer_like_any_other(monkeypatch):
    """Counted, and with its CORS headers, without which the page sees an error of the network:
    both come from the middleware around this one."""
    from app import main
    from app.config import settings
    counted = []
    monkeypatch.setattr(settings, "ANALYTICS_ENABLED", True)
    monkeypatch.setattr(main, "_count_request", lambda *a: counted.append(a[:3]))
    assert send(Upload(LARGEST_BODY * 2)).status_code == 413
    assert counted == [("POST", "/auth/login", 413)]
    assert app.user_middleware[-1].cls is BodyLimit


def test_what_is_no_request_passes_untouched():
    seen = []

    async def inner(scope, receive, send):
        seen.append((scope["type"], await receive()))

    async def startup():
        return {"type": "lifespan.startup"}
    asyncio.run(BodyLimit(inner)({"type": "lifespan"}, startup, None))
    assert seen == [("lifespan", {"type": "lifespan.startup"})]


def test_the_count_is_of_one_request():
    """Two requests that fit are not added up."""
    async def inner(scope, receive, send):
        while (await receive()).get("more_body"):
            pass

    async def ask(limit, size):
        async def receive():
            return {"type": "http.request", "body": b"x" * size, "more_body": False}
        await limit({"type": "http"}, receive, None)

    limit = BodyLimit(inner, largest=10)
    asyncio.run(ask(limit, 8))
    asyncio.run(ask(limit, 8))
    with pytest.raises(HTTPException):
        asyncio.run(ask(limit, 11))
