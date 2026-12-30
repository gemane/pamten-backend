"""The batch door of the language model (`app.scraper.footnote_model`), for the tests of the readers that ask it
(`second_reader_ask`, `departure_reader_ask`). Nobody is asked. Not a test module."""
from app.scraper import footnote_model


class BatchDoor:
    """A test module makes it its reader's: the name its batches carry, its question, the shape of its answer, and ``reply``,
    the answer to every case that `replies` ({url: answer}) does not name. ``room``: the cases that fit a batch; `looks`: how
    often the answers are not there yet."""
    reader = prompt = schema = reply = None
    model, effort = "claude-opus-5-6", "medium"

    def __init__(self, monkeypatch, room=99):
        self.batches, self.sent, self.closed, self.replies, self.looks, self.room = [], {}, [], {}, 0, room
        for name in ("send", "collect", "waiting", "close"):
            monkeypatch.setattr(footnote_model, name, getattr(self, name))

    def send(self, reader, cases, model, prompt, *, schema, effort, about):
        assert (reader, prompt, schema, effort) == (self.reader, self.prompt, self.schema, self.effort)
        batch = {"id": f"msgbatch_{len(self.batches) + 1}", "reader": reader, "about": about, "model": model, "sent_at": "2026-12-29T12:00:00+00:00",
                 "cases": {str(i): c["key"] for i, c in enumerate(cases[:self.room], 1)}}
        self.sent |= {c["key"]: c["text"] for c in cases[:self.room]}
        self.batches.append(batch)
        return batch

    def collect(self, batch, *, schema):
        if self.looks:
            self.looks -= 1
            return None
        return {url: self.replies.get(url, {**self.reply, "model": self.model, "input_tokens": 900, "output_tokens": 100})
                for url in batch["cases"].values()}

    def waiting(self, reader):
        return [b for b in self.batches if b["id"] not in self.closed]

    def close(self, batch):
        self.closed.append(batch["id"])
