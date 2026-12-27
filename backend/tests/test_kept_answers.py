"""An answer that read the whole graph is kept for as long as it was dear
(app.kept_answers, findings item 413)."""
import threading

import pytest

from app import kept_answers


class _Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(kept_answers.time, "monotonic", c)
    kept_answers.forget()
    yield c
    kept_answers.forget()


@pytest.fixture
def beside(monkeypatch):
    """The threads that work an answer out anew, held back until the test runs them."""
    waiting: list = []

    class Held:
        def __init__(self, target, args, daemon):
            assert daemon                                   # none holds the process up when it stops
            self.run = lambda: target(*args)

        def start(self):
            waiting.append(self.run)
    monkeypatch.setattr(kept_answers.threading, "Thread", Held)
    return waiting


def _counting(clock, took: float):
    answers = iter(range(1, 100))

    def compute():
        clock.now += took
        return next(answers)
    return compute


def test_a_quick_answer_is_never_kept(clock):
    compute = _counting(clock, took=0.02)
    assert [kept_answers.kept("k", compute) for _ in range(3)] == [1, 2, 3]


def test_a_dear_one_is_kept_a_hundred_times_as_long_as_it_took(clock, beside):
    compute = _counting(clock, took=2.0)
    assert kept_answers.kept("k", compute) == 1
    clock.now += 199.9
    assert kept_answers.kept("k", compute) == 1 and beside == []
    clock.now += 0.2                                        # aged: nobody waits, one works it out anew
    assert [kept_answers.kept("k", compute) for _ in range(3)] == [1, 1, 1] and len(beside) == 1
    beside.pop()()
    assert kept_answers.kept("k", compute) == 2 and beside == []


def test_an_answer_that_has_become_quick_is_asked_again_each_time(clock, beside):
    assert kept_answers.kept("k", _counting(clock, took=2.0)) == 1
    clock.now += 1000
    quick = _counting(clock, took=0.01)
    kept_answers.kept("k", quick)
    beside.pop()()
    assert [kept_answers.kept("k", quick) for _ in range(2)] == [2, 3] and beside == []


def test_each_key_has_its_own_answer(clock):
    compute = _counting(clock, took=1.0)
    assert [kept_answers.kept(k, compute) for k in ("a", "b", "a")] == [1, 2, 1]


def test_an_aged_answer_outlives_a_database_that_does_not_answer(clock, beside):
    assert kept_answers.kept("k", _counting(clock, took=1.0)) == 1
    clock.now += 1000

    def down():
        raise ConnectionError("unreachable")
    assert kept_answers.kept("k", down) == 1
    beside.pop()()                                          # logged, not raised
    assert kept_answers.kept("k", down) == 1 and len(beside) == 1        # the next request has it tried again


def test_the_first_answer_s_error_reaches_its_caller_and_the_next_one_tries(clock):
    def down():
        raise ConnectionError("unreachable")
    with pytest.raises(ConnectionError):
        kept_answers.kept("k", down)
    assert kept_answers.kept("k", _counting(clock, took=1.0)) == 1


def test_those_who_ask_while_the_first_waits_get_its_answer(monkeypatch):
    kept_answers.forget()
    monkeypatch.setattr(kept_answers, "AT_ONCE", 0.0)
    monkeypatch.setattr(kept_answers, "TIMES_KEPT", 1_000_000)          # not aged before the last has asked
    asked, let_go, got = [], threading.Event(), []

    def compute():
        asked.append(1)
        assert let_go.wait(5)
        return "counted"
    threads = [threading.Thread(target=lambda: got.append(kept_answers.kept("k", compute))) for _ in range(4)]
    for t in threads:
        t.start()
    let_go.set()
    for t in threads:
        t.join(5)
    assert got == ["counted"] * 4 and len(asked) == 1
    kept_answers.forget()


# ── the map's numbers (routers/entities.py) ───────────────────────────────────

@pytest.fixture
def reads(clock, monkeypatch):
    """What the map's routes ask the database, each read taking two seconds."""
    from app.routers import entities
    sent: list[str] = []

    def run_query(statement):
        sent.append(statement)
        clock.now += 2.0
        if "count(e)" not in statement:
            return [{"id": f"e{n}", "name": f"Company {n}", "type": "company"} for n in (1, 2, 3)]
        return [{"country": "KY" if "e.country" in statement else "GB", "cnt": 1}]
    monkeypatch.setattr(entities, "run_query", run_query)
    return sent


def test_the_companies_are_counted_once_for_all_who_open_the_map(client, reads):
    asked = [client.get("/v1/entities/by-country", params={"basis": b}).json() for b in ("jurisdiction", "hq", "jurisdiction")]
    assert asked == [[{"country": "KY", "count": 1}], [{"country": "GB", "count": 1}], [{"country": "KY", "count": 1}]]
    assert client.get("/v1/entities/countries").json() == [{"country": "KY", "count": 1}]        # the same count again
    assert len(reads) == 2


def test_the_list_without_a_country_is_read_once_and_cut_for_each(client, fake_db, reads):
    lists = [client.get("/v1/entities/without-country", params={"limit": n}).json() for n in (2, 3, 1)]
    assert [[c["id"] for c in found] for found in lists] == [["e1", "e2"], ["e1", "e2", "e3"], ["e1"]]
    assert len(reads) == 1
