"""The sample data (`manage.py sample-data`) against a real ArcadeDB: the importers and writers
take it, the API then answers what docs/sample-data.md promises, and nobody but the database is
asked (conftest.py refuses every other host).

A reader or a writer that changes shows here as well: the sample is written through them.
"""
import argparse
import re
from pathlib import Path

import pytest

import manage
import sample_data
from app.config import settings
from app.db.arcadedb import run_sql
from app.db.schema import undeclared_properties

pytestmark = pytest.mark.integration

PAGE = (Path(__file__).resolve().parents[3] / "docs" / "sample-data.md").read_text(encoding="utf-8")


def _run() -> None:
    manage.cmd_sample_data(argparse.Namespace())


@pytest.fixture
def sample(it_db, monkeypatch):
    """The command, run on an empty database, with everything switched on that could ask outside."""
    for name in ("SCRAPER_ENABLED", "SCRAPER_SEC_EDGAR_ENABLED", "GEOCODING_ENABLED", "DEBUG"):
        monkeypatch.setattr(settings, name, True)
    _run()
    return it_db


@pytest.fixture
def api(sample):
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as client:
        yield client


def _get(api, path: str, **more):
    answer = api.get(f"/v1{path}", **more)
    assert answer.status_code == 200, f"{path}: {answer.status_code} {answer.text[:200]}"
    return answer.json()


def _found(api, name: str) -> list[dict]:
    return [hit["node"] for hit in _get(api, "/search/", params={"q": name})]


def _open(api, name: str) -> dict:
    """What a visitor gets who searches for the name and takes the first hit."""
    node = _found(api, name)[0]
    kind = "person" if "full_name" in node else "entity"
    return _get(api, f"/search/{kind}/{node['id']}/full-profile")


def _by(rows: list[dict], side: str) -> dict[str, dict]:
    """The holdings or positions of a profile, by the name at the other end."""
    return {r[side].get("name") or r[side]["full_name"]: r["relationship"] for r in rows}


def _signed_in(api, email: str) -> dict:
    answer = api.post("/v1/auth/login", json={"email": email, "password": sample_data.PASSWORD})
    assert answer.status_code == 200, answer.text
    return {"Authorization": f"Bearer {answer.json()['access_token']}"}


def test_the_api_shows_what_the_page_promises(api):
    promised = re.findall(r"^\| ([^|]+?) \| ", PAGE.split("## What to open")[1].split("## Accounts")[0], re.M)[1:]
    assert len(promised) >= 15
    for name in promised:
        first = _found(api, name)[0]
        names = [first.get("name") or first["full_name"], *(first.get("other_names") or [])]
        assert any(n.lower().startswith(name.lower()) for n in names), (name, names)

    tesselane = _open(api, "Tesselane Systems")
    owners = _by(tesselane["owners"], "owner")
    assert owners["Vesperholm Asset Management, Inc."]["stake_percent"] == 9.1
    assert owners["Corvantic Capital Management LP"]["stale_reason"] == "final_report"
    assert owners["Pellworth Global Investors LLC"]["stake_is_upper_bound"]
    assert owners["Yarrowfen Partners Fund LP"]["held_percent"] == 3.2
    assert owners["Merrivane Bank AG"]["stake_percent"] < 1 and owners["Ines Ashgrove-Tull"]["stake_percent"] < 1
    assert owners["Voting group · 2 parties"]["bloc_percent"] == 51.2
    assert "Torvalind Growth Fund LP" not in owners                       # sold
    subsidiaries = _by(tesselane["subsidiaries"], "entity")
    assert subsidiaries["テッセレーン砂森センサー株式会社"]["stake_percent"] == 50
    assert subsidiaries["Tesselane Australia Pty Ltd"]["stale_reason"] == "ex21_not_listed"
    assert subsidiaries["Tesselane Europe Holding B.V."]["descendants"] == 4
    assert {r["person"]["full_name"]: r["role"]["until"] for r in tesselane["executives"] if r["role"].get("until")} == {
        "Desmond Varnhagen-Pryce": "2031-05-31"}
    assert tesselane["entity"]["former_names"] == ["Orrinshaw Software, Inc.|2016-05-01"]
    assert (tesselane["entity"]["reg_city"], tesselane["entity"]["hq_city"]) == ("Wilmington", "Austin")
    assert tesselane["industry"]["nace_code"] == "58.29"

    pact = _open(api, "Voting group")
    assert {m["party"].get("name") or m["party"]["full_name"] for m in pact["group_members"]} == {
        "Mara Brennigan-Voss", "Brennigan-Voss Family Trust"}
    assert [m["party"]["full_name"] for m in pact["former_members"]] == ["Tobias Etcheverry-Quade"]
    mara = _open(api, "Mara Brennigan-Voss")
    assert mara["positions"] and mara["holdings"] and mara["voting_groups"] and mara["identity"]["merged"]["count"] == 1

    assert _by(_open(api, "Quendrel Robotics")["owners"], "owner").keys() == {"Tesselane Deutschland GmbH"}
    assert len(_open(api, "Tesselane Sunamori Sensors")["owners"]) == 2
    grauwacker = _open(api, "Grauwacker Holding")
    assert (grauwacker["owners"][0]["owner"]["type"], grauwacker["ownership"]["disclosed_pct"]) == ("foundation", 92.5)
    assert _open(api, "Grauwacker Antriebstechnik")["entity"]["gleif_events"]
    assert _open(api, "Grauwacker Polska")["owners"][0]["relationship"]["stale_reason"] == "lei_lapsed"
    assert _open(api, "Lindwurmtal Werkzeuge")["succeeded_by"][0]["name"] == "Grauwacker Maschinenbau GmbH"
    assert _open(api, "Fennimarch Pumpen")["entity"]["dissolved_on"] == "2021-04-30"
    assert len(_open(api, "Ockelmoor")["dual_listed"]) == 1

    preserves = _open(api, "Tullwick Preserves")
    assert {r["stake_percent"] for r in _by(preserves["owners"], "owner").values()} == {50, 25}
    assert len(preserves["executives"]) == 3 and preserves["registered_address"]["count"] == 3
    assert preserves["entity"]["former_names"] == ["VALE AND TULLWICK JAMS LIMITED|2014-06-03"]
    assert _by(_open(api, "Tullwick Holdings")["owners"], "owner").keys() == {"Edith Tullwick-Marsh"}
    assert {n["country"] for n in _found(api, "Nightjarre Trading")} == {"GB", "IE"}
    assert len(_open(api, "Samuel Okonjo-Vail")["holdings"]) == 2


def test_the_timeline_of_the_first_company_tells_its_history(api):
    history = _get(api, f"/relationships/history/lei:{sample_data.lei('TESSELANE')}")
    told = str(history)
    for name in ("Quendrel Robotics GmbH", "412000000", "Orrinshaw Learning, Inc.", "Torvalind Growth Fund LP"):
        assert name in told, name


def test_each_account_opens_what_the_page_says(api):
    for email, role in sample_data.ACCOUNTS.items():
        assert _get(api, "/auth/me", headers=_signed_in(api, email))["role"] == role
    viewer = _signed_in(api, "viewer@example.com")
    assert api.get("/v1/flags", headers=viewer).status_code == 403
    assert len(_get(api, "/flags", headers=_signed_in(api, "moderator@example.com"))) == 2
    admin = _signed_in(api, "admin@example.com")
    pairs = _get(api, "/persons/duplicates", headers=admin)
    assert [{m["full_name"] for m in g["members"]} for g in pairs["groups"]] == [{"Priya Anand Ketteridge-Moss"}]


def test_a_second_run_changes_nothing_and_other_data_is_left_alone(sample, capsys):
    tables = ("Entity", "Person", "OWNS", "HAS_ROLE", "Claim", "StakeHistory", "Flag", "User", "MergeLog")

    def rows():
        return {t: run_sql(f"SELECT count(*) AS n FROM {t}")[0]["n"] for t in tables}
    before = rows()
    assert f"{before['Entity']} companies and\n{before['Person']} people" in PAGE
    capsys.readouterr()
    _run()
    assert capsys.readouterr().out == "The sample data is in this database already; nothing changed.\n"
    assert rows() == before
    assert undeclared_properties() == {}

    run_sql("DELETE FROM User")                                            # no longer the sample, but not empty either
    with pytest.raises(SystemExit):
        _run()
    assert "holds 45 companies already" in capsys.readouterr().out
    assert rows() == {**before, "User": 0}
