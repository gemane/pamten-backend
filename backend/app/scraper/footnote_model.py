"""The one place that calls a language model (app/scraper/proxy_footnotes.py for
an ownership table's footnotes, second_reader_ask.py for the table itself,
departure_reader_ask.py for the announcements who leaves which post,
statement_overlaps.py and statement_explanations.py for holders' own statements).

Anthropic's Messages API through the official SDK, one request per table and
share class, or per case of statements: the task as the system prompt (the same
bytes every time, so the API caches it), the case as the user message, the
answer as JSON of a schema, checked here. Hundreds of cases go as one batch
(`send`, `collect`), at half the price. The key is `ANTHROPIC_API_KEY` (env
only, never logged). What is sent is public filing text — which names people:
the provider is a processor of personal data and is listed in the record of
processing (pamten-legal).

Nothing here decides anything: the caller checks every relation against the
filing (`proxy_footnotes.check`).

**Every request is paid for, so every request passes ONE budget first** — one
for every reader together, never one per reader: this module is the only one
that imports the SDK (a test holds that), and `ask` and `send` the only doors.

- The limits: tokens per run (this process) and per calendar month (UTC, a
  ledger in the bucket that every process and every environment shares).
- A request is sent only when its WORST case still fits both: the text sent,
  COUNTED by the API before it is sent (`messages.count_tokens`, free — an
  estimate from the characters is no bound for text full of numbers), and an
  answer as long as its `max_tokens` allows.
- The worst case is RESERVED in the ledger before the request and replaced by
  what the API reports afterwards — also for an answer that is thrown away. A
  batch reserves the worst case of all its cases together. The
  ledger is one object per request under `footnotes/_usage/YYYY-MM/`, its
  numbers in the key: nothing is read, changed and written back, so two
  commands at once cannot lose each other's entry, and each sees the other's
  reservation before it sends. Whatever goes wrong errs high: a reservation
  that could not be replaced or removed stays counted.
- The limits are a second line: the hard one is the spend limit of the API
  account itself.
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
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


class NoAnswer(Unavailable):
    """The model was asked, and paid, and gave nothing usable: a refusal, an
    answer cut off at `max_tokens`, one not of the schema. Asking the same
    again buys the same, so a reader that works through many cases keeps it
    with the case and goes on (findings item 258: one cut-off answer stopped
    a run at Camping World, and every run after it would have paid for it
    again)."""

    def __init__(self, why: str, model: str, input_tokens: int, output_tokens: int):
        super().__init__(why)
        self.model, self.input_tokens, self.output_tokens = model, input_tokens, output_tokens


class OverBudget(Unavailable):
    """The next request could pass a token limit; it was not sent."""


# ── the budget ────────────────────────────────────────────────────────────────

USAGE_PREFIX = "footnotes/_usage/"

#: what this process has spent; `unrecorded` once the ledger could not be written
_run = {"tokens": 0, "unrecorded": False, "requests": 0}

#: the API calls its count an estimate: this much on top (2 %, at least 16 tokens)
_COUNT_SLACK = 50

_ENTRY_RE = re.compile(r"\.(?:reserved-(\d+)|spent-(\d+)-(\d+))\.json$")


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _usage_key(month: str | None = None) -> str:
    """The month's ledger as ONE file — how it was kept until the entries
    below; what it holds still counts."""
    return f"{USAGE_PREFIX}{month or _month()}.json"


def _entries(month: str | None = None) -> str:
    return f"{USAGE_PREFIX}{month or _month()}/"


def usage(month: str | None = None) -> dict:
    """The month's ledger (UTC, the current one by default): {"requests",
    "input_tokens", "output_tokens", "reserved"} — zeros when nothing was asked
    yet. `reserved`: the worst case of the requests on their way (or of one
    whose entry could not be replaced)."""
    out = {"requests": 0, "input_tokens": 0, "output_tokens": 0, "reserved": 0}
    try:
        out.update(json.loads(objectstore.get(_usage_key(month)) or b"{}"))
    except ValueError:
        # a ledger nobody can read is not an empty one
        raise Unavailable(f"the usage ledger {_usage_key(month)} is not JSON") from None
    listed = objectstore.keys(_entries(month))
    if listed is None:
        raise Unavailable(f"the usage ledger {_entries(month)} could not be listed")
    for key in listed:
        entry = _ENTRY_RE.search(key)
        if not entry:
            raise Unavailable(f"the usage ledger holds an entry nobody can read: {key}")
        reserved, spent_in, spent_out = entry.groups()
        if reserved is not None:
            out["reserved"] += int(reserved)
        else:
            out["requests"] += 1
            out["input_tokens"] += int(spent_in)
            out["output_tokens"] += int(spent_out)
    return out


def worst_case(case: str, prompt: str, max_tokens: int = MAX_TOKENS) -> int:
    """About the most tokens one request can cost, for a dry run that asks
    nobody: the text sent at three characters a token and the longest answer
    the request allows. The request itself is held against the API's own count
    (`ask`), not against this."""
    return (len(prompt) + len(case)) // 3 + max_tokens


def left() -> dict:
    """What may still be spent: {"run", "month"} in tokens, None = no limit.
    The month's room is less what is reserved."""
    month = usage()
    spent = month["input_tokens"] + month["output_tokens"] + month["reserved"]
    return {"run": settings.FOOTNOTE_TOKENS_PER_RUN - _run["tokens"] if settings.FOOTNOTE_TOKENS_PER_RUN else None,
            "month": settings.FOOTNOTE_TOKENS_PER_MONTH - spent if settings.FOOTNOTE_TOKENS_PER_MONTH else None}


def _ready() -> None:
    """Raise when no request may be sent at all — before anything is asked of the API."""
    if not objectstore.enabled():
        # no bucket, no ledger — and no place to keep the answer that was paid for
        raise Unavailable("the object store is off: an answer could not be kept, nor the tokens counted")
    if _run["unrecorded"]:
        raise Unavailable("the usage ledger could not be written after the last request")


def _over(name: str, room: int, need: int) -> OverBudget:
    return OverBudget(f"the token limit per {name} would be passed: {max(room, 0):,} left, "
                      f"the next request may take {need:,}")


def _reserve(need: int) -> str:
    """Write the request's worst case into the month's ledger and return the
    entry's key — or raise, with nothing left behind, when it does not fit.
    Written FIRST and checked after: of two processes at the same moment each
    sees the other's entry, so both may stop, but both can never pass."""
    _ready()
    room = left()                                   # reads the ledger: one nobody can read stops here
    if room["run"] is not None and need > room["run"]:
        raise _over("run", room["run"], need)
    if room["month"] is not None and need > room["month"]:
        raise _over("month", room["month"], need)
    _run["requests"] += 1
    stem = (f"{_entries()}{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-"
            f"{re.sub(r'[^A-Za-z0-9]', '', socket.gethostname())[:24]}-{os.getpid()}-{_run['requests']:05d}")
    key = f"{stem}.reserved-{need}.json"
    if not objectstore.put(key, json.dumps({"reserved": need}).encode(), "application/json"):
        raise Unavailable("the usage ledger could not be written: nothing was sent")
    try:
        month = left()["month"]                     # now with this entry — and with anybody else's since
    except Unavailable:
        objectstore.delete(key)
        raise
    if month is not None and month < 0:
        objectstore.delete(key)                     # not removed = counted: it errs high
        raise _over("month", month + need, need)
    return key


def _release(reservation: str) -> None:
    """Nothing was sent, or the API refused it: the reservation goes. One that
    cannot be removed stays counted — too much, never too little."""
    if not objectstore.delete(reservation):
        log.warning("footnote model: the reservation %s could not be removed and stays counted", reservation)


def _tokens(usage_) -> tuple[int, int]:
    """(in, out) of what the API says a request cost."""
    return ((usage_.input_tokens or 0) + (usage_.cache_read_input_tokens or 0) + (usage_.cache_creation_input_tokens or 0),
            usage_.output_tokens or 0)


def _book(reservation: str, spent_in: int, spent_out: int, number: str = "") -> bool:
    """Write what a request cost beside its reservation, in the month of the
    reservation. ``number``: the case of a batch, whose answers share one."""
    key = _ENTRY_RE.sub(f"{number and '-' + number}.spent-{spent_in}-{spent_out}.json", reservation)
    body = {"requests": 1, "input_tokens": spent_in, "output_tokens": spent_out}
    if objectstore.put(key, json.dumps(body).encode(), "application/json"):
        return True
    # the reservation stays, so the month counts the worst case instead
    _run["unrecorded"] = True
    log.error("footnote model: %s tokens spent and NOT written to the ledger — nobody is asked again in this run",
              f"{spent_in + spent_out:,}")
    return False


def _spend(usage_, reservation: str) -> tuple[int, int]:
    """Count what a request cost, in this process and in the month's ledger:
    the reservation is replaced by what the API reports."""
    spent_in, spent_out = _tokens(usage_)
    _run["tokens"] += spent_in + spent_out
    if _book(reservation, spent_in, spent_out):
        _release(reservation)
    return spent_in, spent_out


# ── the request ───────────────────────────────────────────────────────────────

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


def _client():
    """The SDK's client — or `Unavailable`, before anything is asked of the API."""
    if not settings.ANTHROPIC_API_KEY:
        raise Unavailable("ANTHROPIC_API_KEY is not set")
    _ready()
    import anthropic
    return anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)


def _format(schema: type[BaseModel]) -> dict:
    import anthropic
    return {"type": "json_schema", "schema": anthropic.transform_schema(schema.model_json_schema())}


def _read(response, schema: type[BaseModel], spent_in: int, spent_out: int) -> dict:
    """The fields of a paid answer, with what it cost; `NoAnswer` when it is none."""
    if response.stop_reason != "end_turn":
        # a refusal or a cut-off answer is no answer; a guess is not stored
        raise NoAnswer(f"no answer (stop_reason {response.stop_reason})", response.model, spent_in, spent_out)
    try:
        answer = schema.model_validate_json("".join(b.text for b in response.content if b.type == "text"))
    except ValidationError as exc:
        raise NoAnswer(f"no answer (not of the schema: {exc.error_count()} error(s))",
                       response.model, spent_in, spent_out) from exc
    return {**answer.model_dump(), "model": response.model, "input_tokens": spent_in, "output_tokens": spent_out}


def _counted(client, request: dict, model: str) -> int:
    """The tokens the request's text is — asked of the API, which counts for
    free and sends nothing to a model — with the slack an estimate needs."""
    import anthropic
    try:
        tokens = client.messages.count_tokens(**request).input_tokens
    except anthropic.APIStatusError as exc:
        source_calls.count("anthropic", source_calls.status_kind(exc.status_code), what=f"{model} (count)")
        raise Unavailable(f"HTTP {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        source_calls.count("anthropic", "error", what=f"{model} (count)")
        raise Unavailable(f"not reached: {exc}") from exc
    return tokens + max(tokens // _COUNT_SLACK, 16)


def ask(case: str, model: str, prompt: str, *, schema: type[BaseModel] = Answer,
        max_tokens: int = MAX_TOKENS) -> dict:
    """One answer: the fields of ``schema`` (the table reader's {"relations",
    "not_a_holder", "independent"} by default) with {"model", "input_tokens",
    "output_tokens"} — unchecked. ``prompt``: the task, each reader's own, with
    its ``schema`` and the longest answer it may give, ``max_tokens``. Every
    reader comes through here, and so through the one budget. Raises `Unavailable` (`OverBudget` when a token
    limit stands in the way: nothing was sent)."""
    client = _client()
    import anthropic
    request = dict(
        model=model,
        system=[{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": case}],
        output_config={"format": _format(schema)},
    )
    reservation = _reserve(_counted(client, request, model) + max_tokens)
    try:
        # `messages.create` with the schema, not the SDK's `messages.parse`:
        # that one validates the JSON before it hands anything back, so an
        # answer cut off at `max_tokens` raised — and took the token count of a
        # request that was paid for with it
        response = client.messages.create(max_tokens=max_tokens, **request)
    except anthropic.APIStatusError as exc:
        # 429 and a refused request (a key the API no longer knows, a model it
        # does not serve) are counted as for every source (app/source_calls.py);
        # the API answered with an error, so nothing was spent
        source_calls.count("anthropic", source_calls.status_kind(exc.status_code), what=model)
        _release(reservation)
        raise Unavailable(f"HTTP {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        # no answer reached us — which does not say none was made and paid for:
        # the reservation stays
        source_calls.count("anthropic", "error", what=model)
        raise Unavailable(f"not reached: {exc}") from exc
    source_calls.count("anthropic", "ok", what=model)
    spent_in, spent_out = _spend(response.usage, reservation)      # before anything can throw the answer away: it was paid for
    return _read(response, schema, spent_in, spent_out)


# ── many cases at once ────────────────────────────────────────────────────────

#: the batches on their way, one object each: what was sent, and for whom
BATCHES = "footnotes/_batches/"
#: what the last batch of this process reserved, by batch id: its answers cost
#: less, and the run gets the difference back
_sent: dict[str, int] = {}


def send(reader: str, cases: list[dict], model: str, prompt: str, *, schema: type[BaseModel], effort: str,
         about: dict | None = None) -> dict:
    """Send cases as ONE batch: half the price of `ask`, the answers as a rule
    within the hour, after a day at the latest. ``cases``: [{"key": what the
    answer belongs to, "text", "max_tokens"}]. As many as fit both limits by
    their worst case go, in their order; the rest waits for another batch.
    ``about``: what the reader wants to know again when the answers are here.

    Returns the batch's record {"id", "reader", "about", "model", "reservation",
    "cases": {number: key}, "sent_at"}. It lies in the bucket until `close`, so a run
    that breaks off loses nothing it has paid for. Raises `Unavailable`
    (`OverBudget` when not even the first case fits): nothing was sent."""
    client = _client()
    import anthropic
    rooms = {name: room for name, room in left().items() if room is not None}
    requests, keys, need = [], {}, 0
    for number, case in enumerate(cases, 1):
        request = dict(model=model, system=prompt, messages=[{"role": "user", "content": case["text"]}],
                       output_config={"effort": effort, "format": _format(schema)})
        worst = _counted(client, request, model) + case["max_tokens"]
        tight = min(rooms, key=rooms.get, default=None)
        if tight and need + worst > rooms[tight]:
            if not requests:
                raise _over(tight, rooms[tight], worst)
            break
        need += worst
        keys[str(number)] = case["key"]
        requests.append({"custom_id": str(number), "params": {"max_tokens": case["max_tokens"], **request}})
    if not requests:
        raise Unavailable("no case to send")
    reservation = _reserve(need)
    try:
        # sent ONCE. The SDK repeats a request whose answer did not come; a batch that did arrive would then be made
        # and paid for a second time, and nobody would know of the first
        batch = client.with_options(max_retries=0).messages.batches.create(requests=requests)
    except anthropic.APIStatusError as exc:
        source_calls.count("anthropic", source_calls.status_kind(exc.status_code), what=f"{model} (batch)")
        _release(reservation)
        raise Unavailable(f"HTTP {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        # as in `ask`: perhaps it arrived, and is paid for
        source_calls.count("anthropic", "error", what=f"{model} (batch)")
        raise Unavailable(f"not reached: {exc} The batch may be on its way all the same: "
                          "look in the Console before you send it again") from exc
    source_calls.count("anthropic", "ok", what=f"{model} (batch)")
    _run["tokens"] += need
    _sent[batch.id] = need
    record = {"id": batch.id, "reader": reader, "about": about or {}, "model": model, "reservation": reservation, "cases": keys,
              "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if not objectstore.put(f"{BATCHES}{batch.id}.json", json.dumps(record).encode(), "application/json"):
        # this run can still fetch it; after it nobody would know of it
        log.error("footnote model: batch %s was sent and its record NOT kept — if this run ends before its answers "
                  "are here, they are lost", batch.id)
    return record


def waiting(reader: str) -> list[dict]:
    """The batches of a reader whose answers were not taken over yet, oldest first."""
    keys = objectstore.keys(BATCHES)
    if keys is None:
        raise Unavailable(f"the batches on their way ({BATCHES}) could not be listed")
    out = []
    for key in keys:
        blob = objectstore.get(key)
        try:
            record = json.loads(blob or b"")
        except ValueError:
            raise Unavailable(f"the batch record {key} could not be read") from None
        if record.get("reader") == reader:
            out.append(record)
    return sorted(out, key=lambda r: r["sent_at"])


def collect(record: dict, *, schema: type[BaseModel]) -> dict[str, dict | NoAnswer | None] | None:
    """The answers of a batch, or None while it is on its way: {key: the answer
    as `ask` gives it; `NoAnswer` for one that was paid for and is none; None for
    a case the API did not answer and does not charge — an error, or not reached
    within its day}. The ledger is settled. The caller keeps the answers and then
    calls `close`; a batch collected twice is paid and counted once. The API keeps
    answers for 29 days: after that every case is None, and what they cost stays
    counted as reserved."""
    client = _client()
    import anthropic
    try:
        batch = client.messages.batches.retrieve(record["id"])
        if batch.archived_at:
            log.warning("footnote model: the answers of batch %s, sent %s, are no longer kept; its cases are open again",
                        record["id"], record["sent_at"])
            return dict.fromkeys(record["cases"].values())
        if batch.processing_status != "ended":
            return None
        results = list(client.messages.batches.results(record["id"]))
    except anthropic.APIStatusError as exc:
        raise Unavailable(f"batch {record['id']}: HTTP {exc.status_code}: {exc.message}") from exc
    except Exception as exc:  # noqa: BLE001 - not reached, or the file of answers broke off: the HTTP library's own errors
        raise Unavailable(f"batch {record['id']} not read: {type(exc).__name__}: {exc}") from exc
    out: dict[str, dict | NoAnswer | None] = {}
    spent, booked = 0, True
    for r in results:
        key = record["cases"].get(r.custom_id)
        if key is None:
            log.warning("footnote model: batch %s answers a case it was not given: %s", record["id"], r.custom_id)
            continue
        if r.result.type != "succeeded":
            source_calls.count("anthropic", "error", what=record["model"])
            log.warning("footnote model: batch %s, %s: %s", record["id"], key, r.result.type)
            out[key] = None
            continue
        source_calls.count("anthropic", "ok", what=record["model"])
        spent_in, spent_out = _tokens(r.result.message.usage)
        spent += spent_in + spent_out
        booked = _book(record["reservation"], spent_in, spent_out, r.custom_id) and booked
        try:
            out[key] = _read(r.result.message, schema, spent_in, spent_out)
        except NoAnswer as exc:
            out[key] = exc
    if booked:
        _release(record["reservation"])
    _run["tokens"] += spent - _sent.pop(record["id"], spent)
    return out


def close(record: dict) -> None:
    """A batch's answers are kept: forget it."""
    if not objectstore.delete(f"{BATCHES}{record['id']}.json"):
        log.warning("footnote model: the record of batch %s could not be removed; its answers will be taken over again",
                    record["id"])
