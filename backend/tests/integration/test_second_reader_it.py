"""The second reader's answers on their way into the graph (`second_reader.read`, `named`; `table_pass`), against a real ArcadeDB.
Pieces of EchoStar's and Strive's tables of 2026; the answers lie in the bucket as `manage.py second-reader` leaves them there.
Nobody is asked, and nothing outside the database is read."""
import json
from unittest.mock import patch

import pytest

from tests.scraper.second_reader_cases import ECHOSTAR, MODEL, STRIVE, URL, cell_of, echostar, page, strive

pytestmark = pytest.mark.integration

SID, ISSUER, CIK = "sec-edgar", "sec:0001415404", "0001415404"
TRUST, FOUNDER, DODGE, BLK = "sec:trust", "sec:founder", "sec:dodge", "sec:blk"
FILING = {"form": "DEF 14A", "date": "2026-03-20", "url": URL}
#: the page after EchoStar's table: its heading comes back in one row, which our own reader does not take for one
OVER_THE_PAGE = [["Name", "Ownership", "of Class (2)", "Power (3)"], ["Dodge &amp; Cox (10)", "4,100,000", "2.6%", "*"]]


@pytest.fixture
def bucket(monkeypatch):
    from app import objectstore
    held: dict[str, bytes] = {}
    monkeypatch.setattr(objectstore, "enabled", lambda: True)
    monkeypatch.setattr(objectstore, "get", held.get)
    monkeypatch.setattr(objectstore, "put", lambda key, data, content_type="": held.__setitem__(key, data) or True)
    return held


def _answered(bucket, tables, answer):
    from app.scraper import second_reader as sr
    bucket[sr.SHELF.key_for(URL)] = json.dumps({
        "v": sr.RECORD_VERSION, "url": URL, "form": "DEF 14A", "filed": "2026-03-20", "cik": CIK, "company": "Example Corp",
        "tables": tables, "answers": [{"model": MODEL, "prompt": sr.PROMPT_VERSION, "asked_at": "2026-12-29T12:00:00+00:00",
                                       "input_tokens": 900, "output_tokens": 100, **answer}]}).encode()


def _seed(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for eid, name, key, cik in ((ISSUER, "Example Corp", "example", CIK), (TRUST, "Ramaswamy 2021 Irrevocable Trust", "ramaswamy 2021 irrevocable trust", ""),
                                (DODGE, "Dodge & Cox", "dodge & cox", ""), (BLK, "BlackRock, Inc.", "blackrock", "")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company', name_normalized: '{key}'"
                          + (f", sec_cik: '{cik}'" if cik else "") + "})")
    it_db.run_command(f"CREATE (:Person {{id: '{FOUNDER}', full_name: 'Charles W. Ergen'}})")


def _statement(owner, pct, label="Entity", form="13G", day="2025-02-14", accession="0001140361-25-004656"):
    from app.scraper.sec_writer import _upsert_owns_sec
    _upsert_owns_sec(owner_id=owner, owned_id=ISSUER, source_id=SID, owner_label=label, ownership_type="minority", file_date=day,
                     stake_percent=pct, filing_type=form, share_class="Class A Common Stock",
                     source_url=f"https://www.sec.gov/Archives/edgar/data/1415404/{accession.replace('-', '')}/{accession}-index.htm")


def _pass(html, forms=("10-K", "DEF 14A")):
    """The issuer's table read and applied, as its own scrape does. The statements' cover pages name Dodge & Cox."""
    from app.scraper.table_pass import read_table_and_close
    with patch("app.scraper.proxy_statement.latest_table", return_value=(FILING, html)), \
         patch("app.scraper.sec_lookup._browse_index", return_value=[]), \
         patch("app.scraper.table_pass.statement_persons", return_value=["Dodge & Cox"]):
        return read_table_and_close(ISSUER, CIK, {"cik": "1415404", "filings": {"recent": {"form": list(forms)}}}, write=True, source_id=SID)


def _edges(it_db):
    return {r["a"]: (r["pct"], r["votes"], r["ft"], r["rf"], r["model"], r["why"]) for r in it_db.run_command(
        f"MATCH (a)-[r:OWNS]->(b:Entity {{id: '{ISSUER}'}}) RETURN a.id AS a, r.stake_percent AS pct, r.voting_power_pct AS votes, "
        "r.filing_type AS ft, r.read_from AS rf, r.read_by_model AS model, r.until_reason AS why")}


def _claims(owner):
    from app.claims import claims_for
    return {c["filing_type"]: (c.get("stake_percent"), c.get("voting_power_pct"), c.get("read_from"), c.get("read_by_model"))
            for c in claims_for(from_id=owner, to_id=ISSUER, kind="owns")}


def test_a_holder_only_the_model_named_right_is_written_and_says_who_read_it(it_db, bucket):
    """Our own reader has the trust's row under "Ramaswamy", which is nobody in the graph."""
    _seed(it_db)
    _pass(page(STRIVE))
    assert _edges(it_db) == {} and not [k for k in bucket if "/tables/" in k]
    _answered(bucket, *strive())
    _pass(page(STRIVE))
    assert _edges(it_db) == {TRUST: (14.36, None, "DEF 14A", "table", MODEL, None)}
    assert _claims(TRUST) == {"DEF 14A": (14.36, None, "table", MODEL)}
    from app.routers.search import get_full_profile
    [owner] = get_full_profile(ISSUER)["owners"]
    assert owner["relationship"]["read_by_model"] == MODEL           # what the page marks the row by


def test_a_row_both_read_alike_does_not_say_so(it_db, bucket):
    _seed(it_db)
    _answered(bucket, *echostar())
    _pass(page(ECHOSTAR))
    assert _edges(it_db)[BLK] == (6.6, None, "DEF 14A", "table", None, None)


def test_the_votes_the_model_read_stand_beside_a_statements_stake(it_db, bucket):
    """The holding is the founder's own statement, read by us; the votes on it are the table's, read by the model: the claim says so."""
    _seed(it_db)
    _statement(FOUNDER, 51.6, "Person")
    _answered(bucket, *echostar())
    _pass(page(ECHOSTAR))
    assert _edges(it_db)[FOUNDER] == (51.6, 90.3, "13G", None, None, None)
    assert _claims(FOUNDER)["DEF 14A"] == (None, 90.3, "table", MODEL)
    assert _claims(FOUNDER)["13G"][3] is None


def test_the_holders_next_statement_takes_the_mark_off(it_db, bucket):
    _seed(it_db)
    _answered(bucket, *strive())
    _pass(page(STRIVE))
    _statement(TRUST, 13.9, day="2026-05-14", accession="0001140361-26-019999")
    assert _edges(it_db)[TRUST] == (13.9, None, "13G", None, None, None)


@pytest.mark.parametrize("answered, ended", [(False, "not_in_issuer_table"), (True, None)])
def test_a_holder_the_model_saw_in_the_table_is_not_ended(it_db, bucket, answered, ended):
    """Dodge & Cox's row stands on the next page, where our own reader does not read on. Under 5 % and so written by nobody, it still
    says that the table names the holder."""
    _seed(it_db)
    _statement(DODGE, 5.4)
    html = page(ECHOSTAR, OVER_THE_PAGE)
    if answered:
        from app.scraper import second_reader as sr
        tables, (_, answer) = sr.case_of(html), echostar()
        _answered(bucket, tables, {**answer, "others": [*answer["others"], cell_of(tables, "Dodge & Cox (10)")]})
    _pass(html)
    assert _edges(it_db)[DODGE][5] == ended


def test_an_answer_ends_nothing(it_db, bucket):
    """Where our own reader finds no holder of 5 % the table is no evidence, whatever the model names."""
    _seed(it_db)
    _statement(DODGE, 5.4)
    _answered(bucket, *echostar())
    _pass("<html><body><p>The table could not be read.</p></body></html>")
    assert _edges(it_db)[DODGE][5] is None


def test_a_registered_funds_table_is_not_looked_up(it_db, bucket):
    from app.scraper import second_reader as sr
    _seed(it_db)
    _answered(bucket, *strive())
    with patch.object(sr, "in_force") as looked:
        _pass(page(STRIVE), forms=("N-CSR", "DEF 14A"))
    assert not looked.called and _edges(it_db) == {}


def test_the_statements_pass_looks_for_the_holders_the_model_named(it_db, bucket):
    """`write_table_statements` reads the newest older 13D/G of each holder the table names: of the trust too."""
    from app.scraper import table_pass
    _seed(it_db)
    _statement(BLK, 7.0)
    _answered(bucket, *strive())
    subs = {"cik": "1415404", "filings": {"recent": {"form": ["10-K", "DEF 14A"]}}}
    with patch("app.scraper.sec_client._submissions", return_value=subs), \
         patch("app.scraper.proxy_statement.latest_table", return_value=(FILING, page(STRIVE))), \
         patch.object(table_pass, "_write_statements_around", return_value=({"written": 0}, {"written": 0})) as around:
        table_pass.write_table_statements()
    [call] = around.call_args_list
    assert ["Ramaswamy 2021 Irrevocable Trust"] in [r["names"] for r in call.args[4]["rows"]]
