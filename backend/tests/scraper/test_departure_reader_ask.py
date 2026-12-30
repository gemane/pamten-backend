"""The questions about who leaves (app/scraper/departure_reader_ask.py): which announcements a model is asked about, in which order,
what is kept, and what the person who runs the command is told. The run itself is the second reader's (test_second_reader.py)."""
import json

import httpx
import pytest

from app.scraper import departure_reader as dr, departure_reader_ask as ask, footnote_model, model_run, sec_client
from tests.scraper.departure_reader_cases import GOMEZ, MODEL, TOAST, leaves
from tests.scraper.model_fakes import BatchDoor

ROE = "On May 4, 2026, Jane Roe told Example Corp that her last day will be May 29, 2026."
#: CIK: (name, [(day, text of the item) of each 8-K, the newest first])
FILED = {"11": ("Toast, Inc.", [("2026-10-28", TOAST), ("2026-02-02", "Nothing about anybody we list."), ("2025-06-03", "Elena Gomez goes on.")]),
         "22": ("Example Corp", [("2026-05-04", ROE)]),
         "33": ("A Quiet Company", [("2026-05-04", "On May 4, 2026, Richard Poe resigned from the Board.")])}
SEATS = [("e1", "11", "Toast, Inc.", "Elena Gomez"), ("e1", "11", "Toast, Inc.", "Elena Gomez"), ("e1", "11", "Toast, Inc.", "Aman Narang"),
         ("e2", "22", "Example Corp", "Jane Roe"), ("e3", "33", "A Quiet Company", "John Doe"), ("e4", "44", "Nobody Listed", None)]


def _url(cik, n):
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/00000000000000000{n}/a.htm"


class Model(BatchDoor):
    reader, prompt, schema = "departures", dr.PROMPT, dr.DepartureAnswer
    reply = {"leaving": [], "others": []}


@pytest.fixture
def graph(monkeypatch, bucket):
    from app.db import arcadedb
    monkeypatch.setattr(arcadedb, "run_sql", lambda sql, params=None: [dict(zip(("id", "cik", "name", "person"), s)) for s in SEATS])

    def submissions(cik):
        name, filed = FILED[cik]
        days = [day for day, _ in filed]
        return {"name": name, "filings": {"recent": {
            "form": ["8-K"] * len(filed), "items": ["5.02"] * len(filed), "accessionNumber": [f"0000000000-00-00000{n}" for n in range(len(filed))],
            "primaryDocument": ["a.htm"] * len(filed), "filingDate": days, "reportDate": days}}}

    def text(url, params=None):
        [at] = [(cik, n) for cik in FILED for n in range(3) if url == _url(cik, n)]
        return f"<p>Item 5.02 {FILED[at[0]][1][at[1]][1]}</p><p>SIGNATURES</p>"
    monkeypatch.setattr(sec_client, "_submissions", submissions)
    monkeypatch.setattr(sec_client, "_get_text", text)
    monkeypatch.setattr(model_run.time, "sleep", lambda seconds: None)
    return bucket


def _record(bucket, cik, n):
    return json.loads(bucket[dr.SHELF.key_for(_url(cik, n))])


def test_every_announcement_about_somebody_we_list_is_asked_about_once(graph, monkeypatch):
    """The newest of every company first; not the one that names nobody of ours, nor the company nobody is listed at."""
    model = Model(monkeypatch)
    model.replies = {_url(11, 0): {"leaving": GOMEZ, "others": ["Michael Senno"], "model": MODEL, "input_tokens": 1_900, "output_tokens": 400}}
    out = ask.read_departures()
    assert [list(b["cases"].values()) for b in model.batches] == [[_url(11, 0), _url(22, 0), _url(11, 2)]]
    assert (out["texts"], out["to_ask"], out["answered"], out["stopped"]) == (3, 3, 3, None)
    assert model.sent[_url(22, 0)] == f"COMPANY: Example Corp\nTHE DAY THE REPORT IS ABOUT: May 4, 2026\n\nITEM 5.02\n{ROE}"
    record = _record(graph, 11, 0)
    assert {k: record[k] for k in ("v", "url", "form", "filed", "reported", "cik", "company", "text")} == {
        "v": dr.RECORD_VERSION, "url": _url(11, 0), "form": "8-K", "filed": "2026-10-28", "reported": "2026-10-28", "cik": "11",
        "company": "Toast, Inc.", "text": TOAST}
    assert record["link"].endswith("-index.htm") and record["answers"][0]["leaving"] == GOMEZ
    # and the next run has nobody to ask, but says again what the answers change
    again = ask.read_departures()
    assert (again["to_ask"], len(model.batches), again["lines"]) == (0, 1, out["lines"])


def test_it_says_what_the_model_read_otherwise(graph, monkeypatch):
    model = Model(monkeypatch)
    wrong = leaves("Jane Roe", "her last day will be May 29, 2027", "May 29, 2027", everything=True)
    model.replies = {_url(11, 0): {"leaving": GOMEZ, "others": [], "model": MODEL, "input_tokens": 1_900, "output_tokens": 400},
                     _url(22, 0): {"leaving": [wrong], "others": [], "model": MODEL, "input_tokens": 900, "output_tokens": 100}}
    first, second = ask.read_departures()["lines"]
    assert first == ("Toast, Inc., 2026-10-28 Elena Gomez: CFO until 2027-01-01  →  CFO until 2026-12-31, President until 2026-12-31, "
                     f"every seat until 2027-07-02\n      “{GOMEZ[0]['quote']}”")
    assert second == "Example Corp, 2026-05-04 refused, words that are not in the text: Jane Roe"


def test_who_stays_after_all_is_said_too(graph, monkeypatch):
    Model(monkeypatch).replies = {_url(11, 0): {"leaving": [], "others": ["Elena Gomez"], "model": MODEL, "input_tokens": 1, "output_tokens": 1}}
    assert ask.read_departures()["lines"] == ["Toast, Inc., 2026-10-28 Elena Gomez: CFO until 2027-01-01  →  stays, or no day"]


def test_what_tells_of_somebodys_health_is_not_sent(graph, monkeypatch):
    model = Model(monkeypatch)
    ill = ROE.replace("May 29, 2026.", "May 29, 2026, due to health reasons.")
    monkeypatch.setitem(FILED, "22", ("Example Corp", [("2026-05-04", ill)]))
    out = ask.read_departures()
    assert list(model.batches[0]["cases"].values()) == [_url(11, 0), _url(11, 2)] and out["texts"] == 2
    assert out["lines"] == ["Example Corp, 2026-05-04: not sent, it tells of somebody's health"]
    assert dr.SHELF.key_for(_url(22, 0)) not in graph                    # nor kept beside the answers


def test_a_trial_run_sees_many_companies(graph, monkeypatch):
    model = Model(monkeypatch)
    assert ask.read_departures(limit=2)["to_ask"] == 2 and list(model.batches[0]["cases"].values()) == [_url(11, 0), _url(22, 0)]


def test_a_dry_run_asks_nobody_and_keeps_nothing(graph, monkeypatch):
    model = Model(monkeypatch)
    out = ask.read_departures(dry_run=True)
    assert (out["to_ask"], out["answered"], model.batches, graph) == (3, 0, [], {})
    assert out["worst_case"] > 3 * footnote_model.worst_case("", dr.PROMPT, 4_000)


@pytest.mark.parametrize("which", ["example", "e2"])
def test_one_company(graph, monkeypatch, which):
    model = Model(monkeypatch)
    assert ask.read_departures(company=which)["to_ask"] == 1 and list(model.batches[0]["cases"].values()) == [_url(22, 0)]


def test_no_more_than_a_scrape_reads(graph, monkeypatch):
    from app.scraper import sec_insiders
    monkeypatch.setattr(sec_insiders, "MAX_8K_FETCH", 2)
    assert ask.read_departures(dry_run=True)["to_ask"] == 2


def test_what_cannot_be_read_is_named_or_skipped_and_the_rest_goes_on(graph, monkeypatch):
    model = Model(monkeypatch)
    submissions, text = sec_client._submissions, sec_client._get_text

    def lost(cik):
        if cik == "22":
            raise OSError("no route")
        return submissions(cik)

    def gone(url, params=None):
        if url == _url(11, 0):
            raise httpx.ConnectError("no route")
        return text(url)
    monkeypatch.setattr(sec_client, "_submissions", lost)
    monkeypatch.setattr(sec_client, "_get_text", gone)
    out = ask.read_departures()
    assert list(model.batches[0]["cases"].values()) == [_url(11, 2)]
    assert out["lines"] == ["Example Corp: its filings could not be listed (no route)"] and out["stopped"] is None


def test_a_model_below_the_minimum_is_not_asked(graph, monkeypatch):
    model = Model(monkeypatch)
    assert "below the minimum" in ask.read_departures(model="claude-opus-5-5")["stopped"] and not model.batches


@pytest.mark.parametrize("letters, longest", [(400, 4_000), (12_000, 4_000), (30_000, 10_000)])
def test_the_longest_answer_grows_with_the_text(letters, longest):
    assert ask._longest("x" * letters) == longest
