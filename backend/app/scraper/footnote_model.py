"""The one place that calls a language model (app/scraper/proxy_footnotes.py).

Anthropic's Messages API through the official SDK, one request per table and
share class: the task as the system prompt (the same bytes every time, so the
API caches it), the case as the user message, the answer as a schema-checked
object. The key is `ANTHROPIC_API_KEY` (env only, never logged). What is sent
is public filing text — which names people: the provider is a processor of
personal data and is listed in the record of processing (pamten-legal).

Nothing here decides anything: the caller checks every relation against the
filing (`proxy_footnotes.check`).
"""
from __future__ import annotations

import logging
from typing import Literal

from pydantic import BaseModel

from app import source_calls
from app.config import settings

log = logging.getLogger(__name__)

#: enough for the longest answer seen (OppFi, ten relations) many times over;
#: the model thinks inside this budget too
MAX_TOKENS = 16_000


class Unavailable(Exception):
    """The model could not be asked, or gave nothing usable: no key, the API
    down, a refusal, a cut-off answer. The table stays as filed."""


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


def ask(case: str, model: str) -> dict:
    """One answer: {"relations", "not_a_holder", "independent", "model",
    "input_tokens", "output_tokens"} — unchecked. Raises `Unavailable`."""
    from app.scraper.proxy_footnotes import PROMPT
    if not settings.ANTHROPIC_API_KEY:
        raise Unavailable("ANTHROPIC_API_KEY is not set")
    import anthropic
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    try:
        response = client.messages.parse(
            model=model, max_tokens=MAX_TOKENS,
            system=[{"type": "text", "text": PROMPT, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": case}],
            output_format=Answer,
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
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        # a refusal or a cut-off answer is no answer; a guess is not stored
        raise Unavailable(f"no answer (stop_reason {response.stop_reason})")
    usage = response.usage
    return {**response.parsed_output.model_dump(), "model": response.model,
            "input_tokens": (usage.input_tokens or 0) + (usage.cache_read_input_tokens or 0)
            + (usage.cache_creation_input_tokens or 0),
            "output_tokens": usage.output_tokens}
