"""One run of a reader that asks a model about many filings (`second_reader_ask`,
`departure_reader_ask`): it goes out as batches, at half the price, and nothing that
was paid for is lost.

A batch lies in the bucket (`footnote_model.send`) until its answers are kept with
their filings (`model_answers.Shelf`). A run that broke off, or stopped waiting,
leaves it there, and the next run fetches it before it asks anything new. The case
is kept BEFORE it is sent, since the answer speaks of its words.

Only a command comes here, never a scrape or a rebuild.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Iterator

from pydantic import BaseModel

from app.scraper import footnote_model, proxy_footnotes
from app.scraper.model_answers import Shelf

log = logging.getLogger(__name__)

#: how long a run waits for its batches, and how often it looks
WAIT_MINUTES, LOOK_SECONDS = 90, 30


class Run:
    """``reader``: the name its batches carry. ``what``: what it counts, the key
    of `out`. ``again``: ask where this model has answered. ``limit``: only that
    many cases. ``dry_run``: say what would be asked, ask nobody, fetch and keep
    nothing. ``wait``: the minutes to wait for the answers.

    `out`: {what: the cases looked at, "to_ask", "worst_case" in tokens,
    "waiting": batches of earlier runs, "answered", "no_answer", "unanswered",
    "input_tokens", "output_tokens", "stopped": why it broke off, "lines"}."""

    def __init__(self, reader: str, what: str, shelf: Shelf, schema: type[BaseModel], prompt: str, *, effort: str,
                 model: str | None = None, again: bool = False, limit: int | None = None, dry_run: bool = False,
                 wait: float = WAIT_MINUTES):
        self.reader, self.shelf, self.schema, self.prompt, self.effort = reader, shelf, schema, prompt, effort
        self.model = model or shelf.min_model
        self.again, self.limit, self.dry_run = again, limit, dry_run
        self.until = time.monotonic() + wait * 60
        self.cases: list[dict] = []
        self.out: dict = {what: 0, "to_ask": 0, "worst_case": 0, "waiting": 0, "answered": 0, "no_answer": 0,
                          "unanswered": 0, "input_tokens": 0, "output_tokens": 0, "stopped": None, "lines": []}

    def begin(self) -> None:
        """Refuse a model whose answers would not be used, and fetch the batches
        earlier runs left on their way."""
        if not proxy_footnotes.meets_minimum(self.model, self.shelf.min_model):
            raise footnote_model.Unavailable(f"{self.model} is below the minimum model {self.shelf.min_model}")
        on_their_way = footnote_model.waiting(self.reader)
        self.out["waiting"] = len(on_their_way)
        for batch in [] if self.dry_run else on_their_way:
            if not self._wait_for(batch):
                raise footnote_model.Unavailable(f"batch {batch['id']} of {batch['sent_at']} is still on its way")

    def add(self, record: dict, text: str, longest: int) -> bool:
        """Put a case with those to ask, unless this model has answered it.
        ``text``: what is sent; ``longest``: the longest answer it may take, in
        tokens. Returns whether it is one of them."""
        if self.shelf.asked(record, self.model) and not self.again:
            return False
        self.out["to_ask"] += 1
        self.out["worst_case"] += footnote_model.worst_case(text, self.prompt, longest)
        if not self.dry_run:
            if not self.shelf.save(record):             # the words the answer will speak of
                raise footnote_model.Unavailable(f"the text of {record['url']} could not be kept in the bucket")
            self.cases.append({"key": record["url"], "text": text, "max_tokens": longest})
        return True

    @property
    def full(self) -> bool:
        """Whether the trial run has its number of cases."""
        return bool(self.limit) and self.out["to_ask"] >= self.limit

    def send(self) -> Iterator[dict]:
        """Send the cases, as many a batch as fit the token limits, and give each
        filing's record once its answer is here (`Shelf.in_force`)."""
        while self.cases:
            batch = footnote_model.send(self.reader, self.cases, self.model, self.prompt, schema=self.schema,
                                        effort=self.effort, about={"prompt": self.shelf.prompt})
            sent = list(batch["cases"].values())
            self.cases = self.cases[len(sent):]
            if not self._wait_for(batch):
                raise footnote_model.Unavailable(f"batch {batch['id']} is still on its way — run the command again to fetch it")
            yield from filter(None, map(self.shelf.in_force, sent))

    def _wait_for(self, batch: dict) -> bool:
        """Fetch a batch's answers when they are there; False when time is up first."""
        while (answers := footnote_model.collect(batch, schema=self.schema)) is None:
            if time.monotonic() >= self.until:
                return False
            time.sleep(LOOK_SECONDS)
        self._keep(batch, answers)
        return True

    def _keep(self, batch: dict, answers: dict) -> None:
        """Put a batch's answers with their filings, and only then forget the batch."""
        for url, reply in answers.items():
            if reply is None:                   # there is no answer to be had: the next run asks again
                self.out["unanswered"] += 1
                continue
            record = self.shelf.load(url)
            if record is None:
                raise footnote_model.Unavailable(f"what the model was asked about is gone from the bucket: {self.shelf.key_for(url)}")
            if any(a.get("batch") == batch["id"] for a in record["answers"]):
                continue                        # a run before this one got so far
            entry = {"model": batch["model"], "prompt": batch["about"]["prompt"], "batch": batch["id"], "asked_at": batch["sent_at"]}
            if isinstance(reply, footnote_model.NoAnswer):
                entry |= {"served_by": reply.model, "no_answer": str(reply),
                          "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens}
                self.out["no_answer"] += 1
            else:
                entry |= {"served_by": reply["model"], **{k: v for k, v in reply.items() if k != "model"}}
                self.out["answered"] += 1
            self.out["input_tokens"] += entry["input_tokens"]
            self.out["output_tokens"] += entry["output_tokens"]
            record["answers"].append(entry)
            if not self.shelf.save(record):
                raise footnote_model.Unavailable(f"the answer about {url} could not be kept; the next run fetches the batch again")
        footnote_model.close(batch)
