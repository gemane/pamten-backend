"""The one place that calls a language model (app/scraper/proxy_footnotes.py for
an ownership table's footnotes, app/scraper/statement_overlaps.py for holders'
own statements).

Anthropic's Messages API through the official SDK, one request per table and
share class, or per case of statements: the task as the system prompt (the same bytes every time, so the
API caches it), the case as the user message, the answer as JSON of a schema,
checked here. The key is `ANTHROPIC_API_KEY` (env only, never logged). What is sent
is public filing text — which names people: the provider is a processor of
personal data and is listed in the record of processing (pamten-legal).

Nothing here decides anything: the caller checks every relation against the
filing (`proxy_footnotes.check`).

**Every request is paid for, so every request passes a budget first**: tokens
per run (this process) and per calendar month (a ledger in the bucket,
`footnotes/_usage/YYYY-MM.json`, written after every request). A request is
sent only when its WORST case — the text sent, and an answer as long as
`MAX_TOKENS` allows — still fits both; what the API reports afterwards is what
is counted, also for an answer that is thrown away. The limits are a second
line: the hard one is the spend limit of the API account itself.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ValidationError

from app import objectstore, source_calls
from app.config import settings

log = logging.getLogger(__name__)

#: enough for the longest answer seen (OppFi, ten relations) many times over;
#: the model thinks inside this budget too
MAX_TOKENS = 16_000


class Unavailable(Exception):
    """The model could not be asked, or gave nothing usable: no key, the API
    down, a refusal, a cut-off answer. The table stays as filed."""


class OverBudget(Unavailable):
    """The next request could pass a token limit; it was not sent."""


# ── the budget ────────────────────────────────────────────────────────────────

USAGE_PREFIX = "footnotes/_usage/"

#: what this process has spent; `unrecorded` once the ledger could not be written
_run = {"tokens": 0, "unrecorded": False}


def _usage_key(month: str | None = None) -> str:
    return f"{USAGE_PREFIX}{month or datetime.now(timezone.utc).strftime('%Y-%m')}.json"


def usage(month: str | None = None) -> dict:
    """The month's ledger (UTC, the current one by default): {"requests",
    "input_tokens", "output_tokens"} — zeros when nothing was asked yet."""
    blank = {"requests": 0, "input_tokens": 0, "output_tokens": 0}
    try:
        return {**blank, **json.loads(objectstore.get(_usage_key(month)) or b"{}")}
    except ValueError:
        # a ledger nobody can read is not an empty one
        raise Unavailable(f"the usage ledger {_usage_key(month)} is not JSON") from None


def _task(prompt: str | None) -> str:
    """The task a request is sent with: the caller's, else the table reader's."""
    if prompt is not None:
        return prompt
    from app.scraper.proxy_footnotes import PROMPT
    return PROMPT


def worst_case(case: str, prompt: str | None = None) -> int:
    """The most tokens one request can cost: the text sent at three characters
    a token (English runs nearer four — the estimate errs high on purpose) and
    the longest answer the request allows."""
    return (len(_task(prompt)) + len(case)) // 3 + MAX_TOKENS


def left() -> dict:
    """What may still be spent: {"run", "month"} in tokens, None = no limit."""
    month = usage()
    spent = month["input_tokens"] + month["output_tokens"]
    return {"run": settings.FOOTNOTE_TOKENS_PER_RUN - _run["tokens"] if settings.FOOTNOTE_TOKENS_PER_RUN else None,
            "month": settings.FOOTNOTE_TOKENS_PER_MONTH - spent if settings.FOOTNOTE_TOKENS_PER_MONTH else None}


def _allow(case: str, prompt: str | None = None) -> None:
    """Raise unless the request's worst case fits what is left."""
    if not objectstore.enabled():
        # no bucket, no ledger — and no place to keep the answer that was paid for
        raise Unavailable("the object store is off: an answer could not be kept, nor the tokens counted")
    if _run["unrecorded"]:
        raise Unavailable("the usage ledger could not be written after the last request")
    need = worst_case(case, prompt)
    for name, room in left().items():
        if room is not None and need > room:
            raise OverBudget(f"the token limit per {name} would be passed: {max(room, 0):,} left, "
                             f"the next request may take {need:,}")


def _spend(usage_) -> tuple[int, int]:
    """Count what a request cost, in this process and in the month's ledger."""
    spent_in = (usage_.input_tokens or 0) + (usage_.cache_read_input_tokens or 0) + (usage_.cache_creation_input_tokens or 0)
    spent_out = usage_.output_tokens or 0
    _run["tokens"] += spent_in + spent_out
    try:
        month = usage()
        month.update(requests=month["requests"] + 1, input_tokens=month["input_tokens"] + spent_in,
                     output_tokens=month["output_tokens"] + spent_out)
        written = objectstore.put(_usage_key(), json.dumps(month).encode(), "application/json")
    except Unavailable:
        written = False
    if not written:
        _run["unrecorded"] = True
        log.error("footnote model: %s tokens spent and NOT written to the ledger — nobody is asked again in this run",
                  f"{spent_in + spent_out:,}")
    return spent_in, spent_out


class Relation(BaseModel):
    inner: str
    outer: str
    extent: Literal["full", "partial", "same_block", "unclear"]
    basis: Literal["stated", "inferred"]
    quote: str


class Answer(BaseModel):
    relations: list[Relation]
    not_a_holder: list[str]
    independent: bool


def ask(case: str, model: str, prompt: str | None = None) -> dict:
    """One answer: {"relations", "not_a_holder", "independent", "model",
    "input_tokens", "output_tokens"} — unchecked. ``prompt``: the task (the
    table reader's by default; `statement_overlaps` brings its own). Raises
    `Unavailable` (`OverBudget` when a token limit stands in the way: nothing
    was sent)."""
    PROMPT = _task(prompt)
    if not settings.ANTHROPIC_API_KEY:
        raise Unavailable("ANTHROPIC_API_KEY is not set")
    _allow(case, prompt)
    import anthropic
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    try:
        # `messages.create` with the schema, not the SDK's `messages.parse`:
        # that one validates the JSON before it hands anything back, so an
        # answer cut off at `max_tokens` raised — and took the token count of a
        # request that was paid for with it
        response = client.messages.create(
            model=model, max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": PROMPT, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": case}],
            output_config={"format": {"type": "json_schema", "schema": anthropic.transform_schema(Answer.model_json_schema())}},
        )
    except anthropic.APIStatusError as exc:
        # 429 and a refused request (a key the API no longer knows, a model it
        # does not serve) are counted as for every source (app/source_calls.py)
        source_calls.count("anthropic", source_calls.status_kind(exc.status_code), what=model)
        raise Unavailable(f"HTTP {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        source_calls.count("anthropic", "error", what=model)
        raise Unavailable(f"not reached: {exc}") from exc
    source_calls.count("anthropic", "ok", what=model)
    spent_in, spent_out = _spend(response.usage)      # before anything can throw the answer away: it was paid for
    if response.stop_reason != "end_turn":
        # a refusal or a cut-off answer is no answer; a guess is not stored
        raise Unavailable(f"no answer (stop_reason {response.stop_reason})")
    try:
        answer = Answer.model_validate_json("".join(b.text for b in response.content if b.type == "text"))
    except ValidationError as exc:
        raise Unavailable(f"no answer (not of the schema: {exc.error_count()} error(s))") from exc
    return {**answer.model_dump(), "model": response.model, "input_tokens": spent_in, "output_tokens": spent_out}
