"""What a language model answered about a filing: where it lies, and which answer counts.

Two readers have a model read whole filings, the second one of an ownership table
(`second_reader`) and the one of an 8-K's Item 5.02 (`departure_reader`). What is
asked, what an answer may do and how it is checked is each one's own. That a
question is paid for once is the same for both and stands here: a `Shelf` keeps one
record a filing in the shared bucket, the case as it was sent with every answer to
it. So the answers survive a rebuild, which asks nobody, and since the checks run
anew at every reading, a better check needs no new question.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable

from app import objectstore
from app.scraper import proxy_footnotes

log = logging.getLogger(__name__)


class Shelf:
    """One reader's records. ``folder``: its place beside the footnotes'.
    ``version``: the record's shape, bumped when what is sent changes.
    ``prompt``: the version of the question, bumped with every change of it.
    ``min_model``: the least capable model whose answer is used. ``answered``: a
    field that only a usable answer has — one that was none is kept too, so that
    nobody buys it twice."""

    def __init__(self, folder: str, *, version: int, prompt: int, min_model: str, answered: str):
        self.prefix = proxy_footnotes.PREFIX + folder
        self.version, self.prompt, self.min_model, self.answered = version, prompt, min_model, answered

    def key_for(self, url: str | None) -> str | None:
        """``footnotes/{folder}/{cik}/{accession}.json`` of a filing's URL."""
        key = proxy_footnotes.key_for(url)
        return self.prefix + key[len(proxy_footnotes.PREFIX):] if key else None

    def load(self, url: str | None) -> dict | None:
        """The filing's record from the bucket, or None."""
        key = self.key_for(url)
        blob = objectstore.get(key) if key else None
        if not blob:
            return None
        try:
            return json.loads(blob)
        except ValueError:
            log.warning("model answers: %s is not JSON — ignored", key)
            return None

    def save(self, record: dict) -> bool:
        key = self.key_for(record.get("url"))
        return bool(key) and objectstore.put(key, json.dumps(record, ensure_ascii=False).encode(), "application/json")

    def answers(self, record: dict | None) -> list[dict]:
        """The usable and unusable answers to the current question about the record's case."""
        if not record or record.get("v") != self.version:
            return []
        return [a for a in record.get("answers") or [] if a.get("prompt") == self.prompt]

    def asked(self, record: dict | None, model: str) -> bool:
        """Whether this model was asked the current question about this case — an
        answer that was none counts: the same again buys the same."""
        return any(a.get("model") == model for a in self.answers(record))

    def answer_for(self, record: dict | None) -> dict | None:
        """The answer in force: of those by a model that meets the minimum the most
        capable model's, the newest of these. None when nobody qualified has answered."""
        good = [a for a in self.answers(record)
                if self.answered in a and proxy_footnotes.meets_minimum(a.get("model"), self.min_model)]
        return max(good, key=lambda a: (proxy_footnotes.model_rank(a["model"]), a.get("asked_at") or ""), default=None)

    def in_force(self, url: str | None) -> dict | None:
        """The filing's record with its answer in force under "answer", or None —
        also when the bucket does not answer: a model's reading must not cost a
        pass its own."""
        try:
            record = self.load(url)
            answer = self.answer_for(record)
        except Exception as exc:  # noqa: BLE001 - see above
            log.warning("model answers: the one about %s not read, our own reading counts: %s", url, exc)
            return None
        return {**record, "answer": answer} if answer else None

    def of_company(self, cik: str) -> Callable[[str], dict | None]:
        """`in_force` for the filings of one company, of which a scrape reads a
        dozen: one listing says which of them have a record at all."""
        kept = set(objectstore.keys(f"{self.prefix}{int(cik):010d}/") or ())
        return lambda url: self.in_force(url) if self.key_for(url) in kept else None
