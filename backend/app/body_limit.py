"""The largest request body the API reads.

FastAPI reads a body whole, before it looks at who sends it. What this API takes are the
fields of a form or a list of ids, a few kilobytes, so one that goes on is refused while it
arrives instead of being kept in memory.
"""
from fastapi import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

LARGEST_BODY = 256 * 1024          # bytes


class BodyLimit:
    """Refuses a larger body (HTTP 413). It counts what arrives, since a request need not
    state its length.

    Added to the app before every other middleware, and so the innermost of them: what it
    raises reaches FastAPI, which answers it, and the answer is counted and gets its CORS
    headers like any other.
    """

    def __init__(self, app: ASGIApp, largest: int = LARGEST_BODY):
        self.app = app
        self.largest = largest

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        arrived = 0

        async def counted() -> Message:
            nonlocal arrived
            message = await receive()
            arrived += len(message.get("body", b""))
            if arrived > self.largest:
                raise HTTPException(status_code=413, detail="The request is too large.")
            return message

        await self.app(scope, counted, send)
