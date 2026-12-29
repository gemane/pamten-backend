"""Many cases at once: the batch door of app/scraper/footnote_model.py. Nothing here reaches the API or a bucket."""
import json

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from app.scraper import footnote_model as fm

MODEL = "claude-opus-5-6"
SDK = anthropic.Anthropic       # the fixture below puts another in its place
#: what the API counts for a case's text, and what a case then reserves: the count, its slack (2 %, at least 16), the longest answer
COUNTED, LONGEST = 1000, 4000
NEED = COUNTED + 20 + LONGEST


class Said(BaseModel):
    word: str


class _Usage:
    cache_read_input_tokens, cache_creation_input_tokens = 0, None

    def __init__(self, spent_in, spent_out):
        self.input_tokens, self.output_tokens = spent_in, spent_out


def _message(word="yes", stop="end_turn", spent=(900, 100)):
    text = type("Text", (), {"type": "text", "text": json.dumps({"word": word}) if word else "{"})()
    return type("Message", (), {"stop_reason": stop, "model": MODEL, "content": [text], "usage": _Usage(*spent)})()


def _result(number, message=None, kind="succeeded"):
    return type("Line", (), {"custom_id": number, "result": type("Result", (), {"type": kind, "message": message})()})()


def _error(kind, status=400):
    request = httpx2.Request("POST", "https://api.example.com/v1/messages/batches")
    if kind is anthropic.APIConnectionError:
        return anthropic.APIConnectionError(request=request)
    return kind("no", response=httpx2.Response(status, request=request), body=None)


class Api:
    """The API's batches, as the SDK shows them."""

    def __init__(self):
        self.sent, self.status, self.archived_at, self.results_of, self.refuses = [], "ended", None, [], None
        self.messages = self
        self.batches = self

    def with_options(self, **options):
        return self

    def count_tokens(self, **request):
        return type("Count", (), {"input_tokens": COUNTED})()

    def create(self, requests):
        if self.refuses:
            raise self.refuses
        self.sent.append(requests)
        return type("Batch", (), {"id": f"msgbatch_{len(self.sent)}"})()

    def retrieve(self, batch):
        return type("Batch", (), {"processing_status": self.status, "archived_at": self.archived_at})()

    def results(self, batch):
        yield from self.results_of


@pytest.fixture
def store(monkeypatch):
    """An in-memory bucket."""
    held = {}
    monkeypatch.setattr(fm.objectstore, "enabled", lambda: True)
    monkeypatch.setattr(fm.objectstore, "get", held.get)
    monkeypatch.setattr(fm.objectstore, "put", lambda key, data, content_type=None: held.__setitem__(key, data) or True)
    monkeypatch.setattr(fm.objectstore, "delete", lambda key: held.pop(key, None) is not None or True)
    monkeypatch.setattr(fm.objectstore, "keys", lambda prefix: sorted(k for k in held if k.startswith(prefix)))
    return held


@pytest.fixture
def api(monkeypatch, store):
    """A fresh run, a key, the default limits — and the API above."""
    there = Api()
    monkeypatch.setattr(fm, "_run", {"tokens": 0, "unrecorded": False, "requests": 0})
    monkeypatch.setattr(fm, "_sent", {})
    monkeypatch.setattr(fm.settings, "ANTHROPIC_API_KEY", "not-a-key")
    monkeypatch.setattr(fm.settings, "FOOTNOTE_TOKENS_PER_RUN", 500_000)
    monkeypatch.setattr(fm.settings, "FOOTNOTE_TOKENS_PER_MONTH", 2_000_000)
    monkeypatch.setattr(anthropic, "Anthropic", lambda api_key: there)
    return there


def _cases(n):
    return [{"key": f"filing {i}", "text": f"table {i}", "max_tokens": LONGEST} for i in range(1, n + 1)]


def _send(n=2, **over):
    return fm.send("tables", _cases(n), MODEL, "the task", schema=Said, effort="medium", **over)


def _ledger(store):
    """The month's entries, without the path and the request's id."""
    return sorted(k.split(".", 1)[1] for k in store if k.startswith(fm._entries()))


class TestSending:
    def test_the_cases_go_as_one_batch_each_with_its_number(self, api, store):
        record = _send(about={"prompt": 7})
        [requests] = api.sent
        assert [r["custom_id"] for r in requests] == ["1", "2"]
        assert record["cases"] == {"1": "filing 1", "2": "filing 2"}
        assert (record["reader"], record["model"], record["about"]) == ("tables", MODEL, {"prompt": 7})
        first = requests[0]["params"]
        assert (first["model"], first["system"], first["max_tokens"]) == (MODEL, "the task", LONGEST)
        assert first["messages"] == [{"role": "user", "content": "table 1"}]
        assert first["output_config"]["effort"] == "medium"
        assert list(first["output_config"]["format"]["schema"]["properties"]) == ["word"]

    def test_the_worst_case_of_all_of_them_is_reserved_while_they_are_on_their_way(self, api, store):
        _send(3)
        assert _ledger(store) == [f"reserved-{3 * NEED}.json"]
        assert fm.left() == {"run": 500_000 - 3 * NEED, "month": 2_000_000 - 3 * NEED}

    @pytest.mark.parametrize("limit", ["FOOTNOTE_TOKENS_PER_RUN", "FOOTNOTE_TOKENS_PER_MONTH"])
    def test_as_many_go_as_fit_the_tighter_limit(self, api, store, monkeypatch, limit):
        monkeypatch.setattr(fm.settings, limit, 3 * NEED - 1)
        assert list(_send(5)["cases"].values()) == ["filing 1", "filing 2"]

    def test_a_limit_that_is_just_enough_is_enough(self, api, store, monkeypatch):
        monkeypatch.setattr(fm.settings, "FOOTNOTE_TOKENS_PER_RUN", 2 * NEED)
        assert len(_send(5)["cases"]) == 2

    def test_not_even_one_fits_and_nothing_is_sent(self, api, store, monkeypatch):
        monkeypatch.setattr(fm.settings, "FOOTNOTE_TOKENS_PER_MONTH", NEED - 1)
        with pytest.raises(fm.OverBudget, match="per month"):
            _send()
        assert not api.sent and not store

    def test_no_limit_no_end(self, api, store, monkeypatch):
        monkeypatch.setattr(fm.settings, "FOOTNOTE_TOKENS_PER_RUN", 0)
        monkeypatch.setattr(fm.settings, "FOOTNOTE_TOKENS_PER_MONTH", 0)
        assert len(_send(5)["cases"]) == 5

    def test_a_refused_batch_costs_nothing(self, api, store):
        api.refuses = _error(anthropic.BadRequestError)
        with pytest.raises(fm.Unavailable, match="HTTP 400"):
            _send()
        assert not store and fm.left()["run"] == 500_000

    def test_a_batch_that_perhaps_arrived_keeps_its_reservation(self, api, store):
        api.refuses = _error(anthropic.APIConnectionError)
        with pytest.raises(fm.Unavailable, match="not reached"):
            _send()
        assert _ledger(store) == [f"reserved-{2 * NEED}.json"]

    @pytest.mark.parametrize("breaks", [httpx2.ReadTimeout("no answer"), httpx2.ConnectError("reset")])
    def test_a_batch_is_sent_once_when_the_connection_breaks(self, api, store, monkeypatch, breaks):
        """With the SDK itself, which repeats a request whose answer did not come."""
        asked = []

        def answer(request):
            asked.append(request.url.path)
            if request.url.path.endswith("/count_tokens"):
                return httpx2.Response(200, json={"input_tokens": COUNTED})
            raise breaks
        client = SDK(api_key="not-a-key", http_client=httpx2.Client(transport=httpx2.MockTransport(answer)))
        monkeypatch.setattr(anthropic, "Anthropic", lambda api_key: client)
        with pytest.raises(fm.Unavailable, match="may be on its way all the same"):
            _send()
        assert asked == ["/v1/messages/count_tokens"] * 2 + ["/v1/messages/batches"]
        assert _ledger(store) == [f"reserved-{2 * NEED}.json"]

    def test_no_key_nothing_is_sent(self, api, store, monkeypatch):
        monkeypatch.setattr(fm.settings, "ANTHROPIC_API_KEY", "")
        with pytest.raises(fm.Unavailable, match="ANTHROPIC_API_KEY"):
            _send()
        assert not api.sent and not store

    def test_no_case_no_batch(self, api, store):
        with pytest.raises(fm.Unavailable, match="no case"):
            _send(0)
        assert not api.sent and not store


class TestTheBatchesOnTheirWay:
    def test_a_later_run_finds_the_batches_of_its_reader_the_oldest_first(self, api, store):
        for at, reader in (("2026-12-29T12:00", "tables"), ("2026-12-29T11:00", "tables"), ("2026-12-29T10:00", "statements")):
            store[f"{fm.BATCHES}{at}.json"] = json.dumps({"reader": reader, "sent_at": at}).encode()
        assert [r["sent_at"] for r in fm.waiting("tables")] == ["2026-12-29T11:00", "2026-12-29T12:00"]

    def test_a_batch_is_there_until_its_answers_are_kept(self, api, store):
        record = _send()
        assert fm.waiting("tables") == [record]
        fm.close(record)
        assert fm.waiting("tables") == []

    @pytest.mark.parametrize("broken", [lambda held: None, lambda held: ["footnotes/_batches/a.json"]])
    def test_a_bucket_that_does_not_answer_is_not_an_empty_list(self, api, store, monkeypatch, broken):
        monkeypatch.setattr(fm.objectstore, "keys", lambda prefix: broken(store))
        with pytest.raises(fm.Unavailable, match="could not be"):
            fm.waiting("tables")


class TestCollecting:
    def test_the_whole_way_with_the_sdk_itself(self, api, store, monkeypatch):
        """The API above stands in for the SDK. Here the SDK reads the answers as the API writes them."""
        batch = {"id": "msgbatch_1", "type": "message_batch", "processing_status": "in_progress", "created_at": "2026-12-29T12:00:00Z",
                 "expires_at": "2026-12-30T12:00:00Z", "ended_at": None, "archived_at": None, "cancel_initiated_at": None, "results_url": None,
                 "request_counts": {"processing": 2, "succeeded": 0, "errored": 0, "canceled": 0, "expired": 0}}
        message = {"id": "msg_1", "type": "message", "role": "assistant", "model": MODEL, "stop_reason": "end_turn", "stop_sequence": None,
                   "content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": '{"word": "yes"}'}],
                   "usage": {"input_tokens": 900, "output_tokens": 100, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}
        lines = [{"custom_id": "2", "result": {"type": "errored", "error": {"type": "error", "error": {"type": "api_error", "message": "no"}}}},
                 {"custom_id": "1", "result": {"type": "succeeded", "message": message}}]
        sent = []

        def answer(request):
            path = request.url.path
            if path.endswith("/count_tokens"):
                return httpx2.Response(200, json={"input_tokens": COUNTED})
            if path.endswith("/results"):
                return httpx2.Response(200, text="".join(json.dumps(line) + "\n" for line in lines))
            if request.method == "POST":
                sent.append(json.loads(request.content))
            return httpx2.Response(200, json=batch)
        client = SDK(api_key="not-a-key", http_client=httpx2.Client(transport=httpx2.MockTransport(answer)))
        monkeypatch.setattr(anthropic, "Anthropic", lambda api_key: client)

        record = _send()
        assert [r["custom_id"] for r in sent[0]["requests"]] == ["1", "2"] and record["id"] == "msgbatch_1"
        assert fm.collect(record, schema=Said) is None
        batch.update(processing_status="ended", results_url="https://api.anthropic.com/v1/messages/batches/msgbatch_1/results")
        assert fm.collect(record, schema=Said) == {
            "filing 1": {"word": "yes", "model": MODEL, "input_tokens": 900, "output_tokens": 100}, "filing 2": None}
        assert _ledger(store) == ["spent-900-100.json"]
        batch.update(archived_at="2027-01-27T12:00:00Z", results_url=None)
        assert fm.collect(record, schema=Said) == {"filing 1": None, "filing 2": None}

    def test_nothing_while_it_is_on_its_way(self, api, store):
        record = _send()
        api.status = "in_progress"
        assert fm.collect(record, schema=Said) is None
        assert _ledger(store) == [f"reserved-{2 * NEED}.json"]

    def test_answers_the_api_no_longer_keeps_leave_their_cases_open(self, api, store):
        record = _send()
        api.archived_at, api.results_of = "2027-01-27T12:00:00Z", [_result("1", _message())]
        assert fm.collect(record, schema=Said) == {"filing 1": None, "filing 2": None}
        assert _ledger(store) == [f"reserved-{2 * NEED}.json"]        # they were paid for

    def test_every_answer_goes_to_its_case_and_costs_what_the_api_says(self, api, store):
        record = _send()
        api.results_of = [_result("2", _message("two", spent=(800, 60))), _result("1", _message("one"))]
        answers = fm.collect(record, schema=Said)
        assert answers == {"filing 1": {"word": "one", "model": MODEL, "input_tokens": 900, "output_tokens": 100},
                           "filing 2": {"word": "two", "model": MODEL, "input_tokens": 800, "output_tokens": 60}}
        assert _ledger(store) == ["spent-800-60.json", "spent-900-100.json"]
        assert fm.usage() == {"requests": 2, "input_tokens": 1700, "output_tokens": 160, "reserved": 0}
        assert fm.left()["run"] == 500_000 - 1860

    def test_an_answer_cut_off_is_paid_for_and_is_none(self, api, store):
        record = _send(3)
        api.results_of = [_result("1", _message(stop="max_tokens")), _result("2", _message(word="")), _result("3", _message(stop="refusal"))]
        answers = fm.collect(record, schema=Said)
        assert [str(answers[f"filing {i}"]) for i in (1, 2, 3)] == [
            "no answer (stop_reason max_tokens)", "no answer (not of the schema: 1 error(s))", "no answer (stop_reason refusal)"]
        assert {type(a) for a in answers.values()} == {fm.NoAnswer}
        assert fm.usage()["requests"] == 3

    @pytest.mark.parametrize("kind", ["errored", "expired", "canceled"])
    def test_a_case_the_api_did_not_answer_costs_nothing(self, api, store, kind):
        record = _send()
        api.results_of = [_result("1", _message()), _result("2", kind=kind)]
        assert fm.collect(record, schema=Said)["filing 2"] is None
        assert _ledger(store) == ["spent-900-100.json"]

    def test_collected_twice_it_is_counted_once(self, api, store):
        """The run ended before the answers were kept: the next one fetches them again."""
        record = _send()
        api.results_of = [_result("1", _message()), _result("2", _message())]
        first = fm.collect(record, schema=Said)
        assert fm.collect(record, schema=Said) == first
        assert fm.usage() == {"requests": 2, "input_tokens": 1800, "output_tokens": 200, "reserved": 0}

    def test_the_batch_of_an_earlier_run_is_not_charged_to_this_one(self, api, store, monkeypatch):
        record = _send()
        monkeypatch.setattr(fm, "_run", {"tokens": 0, "unrecorded": False, "requests": 0})
        monkeypatch.setattr(fm, "_sent", {})
        api.results_of = [_result("1", _message()), _result("2", _message())]
        fm.collect(record, schema=Said)
        assert fm.left() == {"run": 500_000, "month": 2_000_000 - 2000}

    def test_an_answer_booked_in_the_month_it_was_reserved_in(self, api, store, monkeypatch):
        monkeypatch.setattr(fm, "_month", lambda: "2026-12")
        record = _send(1)
        monkeypatch.setattr(fm, "_month", lambda: "2027-01")
        api.results_of = [_result("1", _message())]
        fm.collect(record, schema=Said)
        assert (fm.usage("2026-12")["requests"], fm.usage("2027-01")["requests"]) == (1, 0)

    def test_a_ledger_that_cannot_be_written_keeps_the_reservation(self, api, store, monkeypatch):
        record = _send()
        api.results_of = [_result("1", _message()), _result("2", _message())]
        monkeypatch.setattr(fm.objectstore, "put", lambda key, data, content_type=None: False)
        assert set(fm.collect(record, schema=Said)) == {"filing 1", "filing 2"}
        assert _ledger(store) == [f"reserved-{2 * NEED}.json"]
        with pytest.raises(fm.Unavailable, match="ledger"):
            _send()

    @pytest.mark.parametrize("breaks", [_error(anthropic.APIConnectionError), _error(anthropic.InternalServerError, 500),
                                        httpx2.RemoteProtocolError("peer closed connection")])
    def test_answers_that_break_off_are_fetched_another_time(self, api, store, breaks):
        record = _send()

        def results(batch):
            yield _result("1", _message())
            raise breaks
        api.results = results
        with pytest.raises(fm.Unavailable, match=record["id"]):
            fm.collect(record, schema=Said)
        assert _ledger(store) == [f"reserved-{2 * NEED}.json"] and fm.waiting("tables") == [record]

    def test_an_answer_to_a_case_nobody_sent_is_left_out(self, api, store):
        record = _send(1)
        api.results_of = [_result("1", _message()), _result("9", _message())]
        assert list(fm.collect(record, schema=Said)) == ["filing 1"]
