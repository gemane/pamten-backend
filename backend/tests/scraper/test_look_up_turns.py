"""How many look-ups run at once, and how many one account gets.

A look-up asks the sources for up to a minute. Each of them holds one of the threads that
answer everybody, so a few run and the rest are answered from the database. The look-ups here
overlap for real: the fake source asks for the next one while it is itself being asked.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.scraper import ondemand
from app.scraper.scraper_registry import ScraperSpec, register

NOW = datetime.now(timezone.utc)
FRESH = {"id": "e1", "on_demand_scraped": True, "scrape_depth": 2, "last_scraped_at": NOW.isoformat()}
OLD_PERSON = {"id": "p1", "full_name": "Jane Example", "on_demand_scraped": True, "scrape_depth": 1,
              "last_scraped_at": (NOW - timedelta(days=400)).isoformat()}


class Sources:
    """One instant source and a database that knows no company. `asked` is what the source was
    asked for, `then` what happens while it answers."""

    def __init__(self):
        self.asked: list[str] = []
        self.then = lambda query: None
        self.company = None
        self.person = None

    def run(self, query, depth, country=None):
        self.asked.append(query)
        self.then(query)
        return {"status": "ok", "total": 1, "entity_id": "e1"}


@pytest.fixture
def sources(monkeypatch):
    from contextlib import nullcontext
    from app import name_search, profile
    from app.scraper import run_log, scraper_registry

    fake = Sources()
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_AUTODEDUP_ENABLED", False)
    monkeypatch.setattr(run_log, "record_run", lambda *a, **k: nullcontext({}))
    monkeypatch.setattr(scraper_registry, "_registry", {})
    monkeypatch.setattr("app.db.arcadedb.run_sql", lambda *a, **k: [])
    monkeypatch.setattr(name_search, "resolve_best_entity", lambda q, country=None: fake.company)
    monkeypatch.setattr(name_search, "resolve_best_person", lambda q: fake.person)
    monkeypatch.setattr(profile, "of_company", lambda eid: {"entity": {"id": eid, "scrape_depth": 1}})
    monkeypatch.setattr(profile, "of_person", lambda pid: {"person": {"id": pid}})
    monkeypatch.setattr("app.suppressions.load_suppressed_nodes", lambda session: set())
    register(ScraperSpec("wikidata", fake.run, lambda: True, kind="instant", depth_aware=True))
    return fake


def look_up(query, account="anna", **more):
    return ondemand.ensure_scrape(query, account=account, **more)


def running(sources, accounts):
    """Let one look-up of each of `accounts` run, and return what `inside` answers while all do."""
    def start(inside):
        answers = []

        def while_asked(query):
            n = len(sources.asked)
            if n < len(accounts):
                look_up(f"Company {n}", accounts[n])
            elif n == len(accounts):
                answers.append(inside())

        sources.then = while_asked
        look_up("Company 0", accounts[0])
        return answers[0]
    return start


def test_an_account_gets_two_at_once(sources):
    answer = running(sources, ["anna", "anna"])(lambda: look_up("Third"))
    assert (answer["scraped"], answer["reason"]) == (False, "busy")
    assert "Third" not in sources.asked


def test_another_account_is_not_held_up_by_it(sources):
    answer = running(sources, ["anna", "anna"])(lambda: look_up("Third", "ben"))
    assert answer["scraped"] and "Third" in sources.asked


def test_the_server_runs_four_at_once_whoever_asks(sources):
    answer = running(sources, ["anna", "ben", "carl", "dora"])(lambda: look_up("Fifth", "emil"))
    assert answer["reason"] == "busy" and "Fifth" not in sources.asked


def test_a_place_is_free_again_when_its_look_up_ends(sources):
    running(sources, ["anna", "anna"])(lambda: None)
    sources.then = lambda query: None
    assert look_up("Later")["scraped"]
    assert ondemand._inflight == {}


def test_a_look_up_that_breaks_frees_its_place(sources, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no such luck")
    monkeypatch.setattr(ondemand, "_run_instant_sources", broken)
    with pytest.raises(RuntimeError):
        look_up("Acme")
    assert ondemand._inflight == {}


def test_a_search_that_is_being_asked_is_not_asked_again(sources):
    answers = running(sources, ["anna"])(lambda: [look_up("Company 0", "ben")["reason"] for _ in range(2)])
    assert answers == ["in_progress"] * 2 and sources.asked == ["Company 0"]


def test_the_same_name_in_another_country_is_another_search(sources):
    answer = running(sources, ["anna"])(lambda: look_up("Company 0", "ben", country="DE"))
    assert answer["scraped"]


def test_a_busy_answer_carries_what_the_database_has(sources):
    def ask():
        sources.company = {**FRESH, "last_scraped_at": OLD_PERSON["last_scraped_at"]}
        return look_up("Known")
    answer = running(sources, ["anna", "anna"])(ask)
    assert answer["reason"] == "busy" and answer["entity_id"] == "e1"
    assert answer["profile"]["entity"]["id"] == "e1"


def test_an_account_has_so_many_an_hour(sources, monkeypatch):
    monkeypatch.setattr(ondemand, "PER_ACCOUNT_AN_HOUR", 3)
    assert [look_up(f"Company {n}")["reason"] for n in range(4)] == ["absent"] * 3 + ["busy"]
    assert look_up("Company 9", "ben")["scraped"]


def test_what_the_database_answers_is_not_counted(sources, monkeypatch):
    monkeypatch.setattr(ondemand, "PER_ACCOUNT_AN_HOUR", 1)
    sources.company = FRESH
    assert [look_up("Acme")["reason"] for _ in range(3)] == ["fresh"] * 3
    sources.company = None
    assert look_up("Other")["scraped"]


def test_a_refused_look_up_is_not_counted(sources, monkeypatch):
    monkeypatch.setattr(ondemand, "PER_ACCOUNT_AN_HOUR", 3)
    assert running(sources, ["anna", "anna"])(lambda: look_up("Third"))["reason"] == "busy"
    sources.then = lambda query: None
    assert look_up("Third")["scraped"]


def test_look_ups_that_start_at_one_moment_are_counted_one_after_the_other(sources, monkeypatch):
    """Ten accounts at once. Between looking and taking the place somebody else gets a turn."""
    from concurrent.futures import ThreadPoolExecutor
    from time import sleep
    look = ondemand._why_not

    def look_slowly(key, account):
        why_not = look(key, account)
        sleep(0.005)
        return why_not
    monkeypatch.setattr(ondemand, "_why_not", look_slowly)
    sources.then = lambda query: sleep(0.2)
    with ThreadPoolExecutor(10) as pool:
        reasons = list(pool.map(lambda n: look_up(f"Company {n}", f"user-{n}")["reason"], range(10)))
    assert sorted(reasons) == ["absent"] * 4 + ["busy"] * 6


def test_a_command_asks_without_a_limit(sources, monkeypatch):
    monkeypatch.setattr(ondemand, "PER_ACCOUNT_AN_HOUR", 0)
    answer = running(sources, [None] * 4)(lambda: look_up("Fifth", None))
    assert answer["scraped"]


def test_a_person_takes_a_place_too(sources, monkeypatch):
    held = []

    def person_scrape(query, country=None):
        held.append(dict(ondemand._inflight))
        return {"status": "ok", "person_id": "p1"}
    monkeypatch.setattr("app.scraper.runner.run_scrape_person", person_scrape)
    sources.person = OLD_PERSON
    assert look_up("Jane Example")["scraped"]
    assert list(held[0].values()) == ["anna"] and ondemand._inflight == {}


def test_a_person_is_answered_from_the_database_when_it_is_busy(sources, monkeypatch):
    monkeypatch.setattr("app.scraper.runner.run_scrape_person",
                        lambda *a, **k: pytest.fail("asked although it was busy"))

    def ask():
        sources.person = OLD_PERSON
        return look_up("Jane Example")
    answer = running(sources, ["anna", "anna"])(ask)
    assert (answer["kind"], answer["reason"], answer["scraped"]) == ("person", "busy", False)
    assert answer["person_id"] == "p1" and answer["profile"]["person"]["id"] == "p1"


def test_a_person_the_database_knows_well_takes_no_place(sources):
    def ask():
        sources.person = {**OLD_PERSON, "last_scraped_at": NOW.isoformat()}
        return look_up("Jane Example")
    assert running(sources, ["anna", "anna"])(ask)["reason"] == "fresh"


def test_a_person_nobody_knew_is_asked_for_in_the_same_place(sources, monkeypatch):
    held = []

    def person_scrape(query, country=None):
        held.append(dict(ondemand._inflight))
        return {"status": "ok", "person_id": "p1"}
    monkeypatch.setattr("app.scraper.runner.run_scrape_person", person_scrape)
    monkeypatch.setattr(sources, "run", None)
    monkeypatch.setattr(ondemand, "_run_instant_sources",
                        lambda *a: {"status": "ok", "names_run": [], "target_id": None})
    assert look_up("Jane Example")["kind"] == "person"
    assert list(held[0].values()) == ["anna"]


@pytest.fixture
def signed_in(client, monkeypatch):
    """The page of a verified user."""
    from app.auth.dependencies import require_contributor, require_verified
    from app.main import app
    for who in (require_verified, require_contributor):
        monkeypatch.setitem(app.dependency_overrides, who, lambda: {"sub": "user-7", "role": "contributor"})
    return client


def test_the_page_asks_in_the_name_of_its_user(signed_in, monkeypatch):
    asked = {}
    monkeypatch.setattr(ondemand, "ensure_scrape", lambda *a, **k: asked.update(k) or {"scraped": False})
    assert signed_in.post("/v1/scraper/ensure", json={"query": "Acme"}).status_code == 200
    assert asked["account"] == "user-7"


@pytest.mark.parametrize("route", ["ensure", "run"])
def test_a_text_longer_than_any_name_is_not_looked_up(signed_in, monkeypatch, route):
    from contextlib import nullcontext
    from app.scraper import router
    monkeypatch.setattr(router, "record_run", lambda *a, **k: nullcontext({}))
    monkeypatch.setattr(ondemand, "ensure_scrape", lambda *a, **k: {"scraped": False})
    monkeypatch.setattr(router, "run_scrape", lambda *a, **k: {"status": "ok"})
    answers = [signed_in.post(f"/v1/scraper/{route}", json={"query": "x" * n}).status_code for n in (500, 501)]
    assert answers == [200, 422]
