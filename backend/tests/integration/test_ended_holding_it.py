"""What a 13D/G holding states that has ended (findings item 480), on a real
ArcadeDB. A company's scrape divides every holder's count by the newest total
there is, then finds out which of the holdings are over: the 16.2 % of a
subsidiary whose parent has reported for it since March 2025 stood as 10.1 %,
by a total of the November after next, in the history and among the company's
totals as well. The figure of an ended holding is that of its last day."""
from contextlib import nullcontext

import pytest

from app import stake_history
from app.db import edge_filters
from app.scraper.sec_writer import CLASS_ENDED, _upsert_owns_sec, close_at_class_end, close_passed_to_estate, end_holding, ends_by_rule, settle_ends
from app.stake_history import history_for_entity, one_statement_per_run, settle_ended, settle_pair, share_totals

pytestmark = pytest.mark.integration

SID, ISSUER, HOLDER, PERSON, GROUP = "sec-edgar", "sec:0000000010", "sec:0000000020", "sec:0000000040", "group-1"


def _url(accession, cik=10):
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"


OLD, STATEMENT, NEWER = "0000000020-23-000003", "0000000020-24-000007", "0000000020-26-000009"
END = {"date": "2025-03-31", "form": "25-NSE", "class": "Common Stock", "url": _url("0000876661-25-000282")}
#: … as the holder filed it, and as the issuer's scrape divides it
FILED = {"stake_percent": 16.2, "filed_stake_percent": None, "shares_outstanding": 128_000_000, "denominator_date": None}
DIVIDED = {"stake_percent": 10.1102, "filed_stake_percent": 16.2, "shares_outstanding": 205_100_000, "denominator_date": "2026-11-02"}


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(edge_filters, "today", lambda: "2026-12-31")
    monkeypatch.setattr("app.scraper.sec_writer.today", lambda: "2026-12-31")


@pytest.fixture
def pair(it_db):
    it_db.run_command(f"CREATE (:Source {{id: '{SID}', name: 'SEC EDGAR'}})")
    for eid, name in ((ISSUER, "Example Issuer Inc"), (HOLDER, "Example Capital LLC")):
        it_db.run_command("CREATE (:Entity {id: $id, name: $n, name_normalized: $k, type: 'company', sec_cik: $c})",
                          {"id": eid, "n": name, "k": name.lower(), "c": eid[4:]})
    it_db.run_command("CREATE (:Person {id: $id, full_name: 'Jane Example', sec_cik: '0000000040'})", {"id": PERSON})
    it_db.run_command("CREATE (:VotingGroup {id: $id, name: 'Joint filing · Jane Example and 2 affiliates', type: 'voting_group'})",
                      {"id": GROUP})
    return it_db


def _write(figure=DIVIDED, owner=HOLDER, accession=STATEMENT, **over):
    """The holder's 13G/A of February 2024, by default as the issuer's scrape writes it."""
    _upsert_owns_sec(**{**dict(owner_id=owner, owned_id=ISSUER, source_id=SID, ownership_type="minority",
                               file_date="2024-02-09", event_date="2023-12-31", shares=20_736_000,
                               share_class="Common Stock", filing_type="13G/A", since_date="2024-02-09",
                               since_basis="amendment", source_url=_url(accession)), **figure, **over})


def _edges(it_db, owner=HOLDER):
    return it_db.run_command("MATCH (o)-[r:OWNS]->(:Entity {id: $i}) WHERE o.id = $o RETURN r ORDER BY r.source_date",
                             {"o": owner, "i": ISSUER})


def _figure(row) -> dict:
    return {f: row.get(f) for f in FILED}


def _claim(it_db, owner=HOLDER) -> dict:
    [claim] = it_db.run_command("MATCH (c:Claim) WHERE c.from_id = $o RETURN c", {"o": owner})
    return claim


def _rows():
    return [(r["as_of"], r["stake_percent"], bool(r["restated"])) for r in history_for_entity(ISSUER)]


def _states(it_db, figure, until=END["date"], owner=HOLDER):
    [edge] = _edges(it_db, owner)
    assert (_figure(edge), edge.get("until")) == (figure, until)
    claim = _claim(it_db, owner)
    assert {f: claim.get(f) for f in FILED if f != "filed_stake_percent"} == {f: figure[f] for f in FILED if f != "filed_stake_percent"}


def _read_again(it_db, **over):
    """The issuer's scrape: every statement anew, then the rules."""
    with one_statement_per_run():
        ended = ends_by_rule(ISSUER)
        _write(**over)
        close_at_class_end(ISSUER, [END])
        settle_ends(ISSUER, ended, {CLASS_ENDED})


def test_ended_in_the_run_that_divided_it_a_holding_states_what_was_filed(pair):
    _read_again(pair)
    _states(pair, FILED)
    assert _rows() == [] and share_totals(history_for_entity(ISSUER), ISSUER) == []
    before = _edges(pair)
    _read_again(pair)
    _states(pair, FILED)
    assert _rows() == [] and {k: v for k, v in _edges(pair)[0].items() if k != "last_scraped_at"} == \
        {k: v for k, v in before[0].items() if k != "last_scraped_at"}


def test_so_it_does_when_a_finishing_step_ends_it(pair):
    _write()
    assert _rows() == [("2023-12-31", 16.2, False), ("2026-11-02", 10.1102, True)]
    assert close_at_class_end(ISSUER, [END]) == 1
    _states(pair, FILED)
    # the one statement that is left replaced none: the claim holds it
    assert _rows() == []


def test_the_statements_before_it_stay_in_the_history(pair):
    _write(dict(FILED, stake_percent=8.0), accession=OLD, file_date="2023-02-10", event_date="2022-12-31", shares=10_240_000)
    _write()
    assert _rows() == [("2022-12-31", 8.0, False), ("2023-12-31", 16.2, False), ("2026-11-02", 10.1102, True)]
    close_at_class_end(ISSUER, [END])
    _states(pair, FILED)
    assert _rows() == [("2022-12-31", 8.0, False), ("2023-12-31", 16.2, False)]


@pytest.mark.parametrize("size", [1, 0.2])
def test_a_total_of_before_the_end_stands_however_often_it_is_read(pair, size):
    """… also where the holding is too small for the history to have kept it."""
    def of(figure):
        return {**figure, **{f: round(figure[f] * size, 4) for f in ("stake_percent", "filed_stake_percent") if figure[f]}}
    then = of({"stake_percent": 15.9018, "filed_stake_percent": 16.2, "shares_outstanding": 130_400_000, "denominator_date": "2025-02-10"})
    shares = round(20_736_000 * size)
    _write(then, shares=shares)
    close_at_class_end(ISSUER, [END])
    _states(pair, then)
    rows = _rows()
    assert rows == ([("2023-12-31", 16.2, False), ("2025-02-10", 15.9018, True)] if size == 1 else [])
    _read_again(pair, figure=of(DIVIDED), shares=shares)
    _states(pair, then)
    assert _rows() == rows


def test_a_total_of_before_the_end_that_an_earlier_scrape_had_stands(pair):
    """The company was read in 2025, and again after the merger: the edge and the claim know the newer total alone, the history
    both."""
    then = {"stake_percent": 15.9018, "filed_stake_percent": 16.2, "shares_outstanding": 130_400_000, "denominator_date": "2025-02-10"}
    _write(then)
    _write()
    assert _rows() == [A, ("2025-02-10", 15.9018, True), A_DIVIDED]
    assert close_at_class_end(ISSUER, [END]) == 1
    _states(pair, then)
    assert _rows() == [A, ("2025-02-10", 15.9018, True)]


def test_what_the_statement_before_it_came_to_is_not_its_figure(pair):
    _write({"stake_percent": 7.2, "filed_stake_percent": 8.0, "shares_outstanding": 142_222_222, "denominator_date": "2023-06-30"},
           accession=OLD, file_date="2023-02-10", event_date="2022-12-31", shares=10_240_000)
    _write()
    before = [("2022-12-31", 8.0, False), ("2023-06-30", 7.2, True)]
    assert _rows() == [*before, A, A_DIVIDED]
    assert close_at_class_end(ISSUER, [END]) == 1
    _states(pair, FILED)
    assert _rows() == [*before, A]


def test_another_holder_of_the_same_statement_keeps_what_the_run_has_still_to_write(pair):
    with one_statement_per_run():
        _write()
        _write({**DIVIDED, "stake_percent": 6.2409, "filed_stake_percent": 10.0}, owner=PERSON, owner_label="Person", shares=12_800_000)
        [rid] = [r["rid"] for r in pair.run_sql(f"SELECT @rid AS rid FROM OWNS WHERE @out.id = '{HOLDER}'")]
        end_holding(rid, END["date"], CLASS_ENDED, END["url"])
    _states(pair, FILED)
    _states(pair, {**DIVIDED, "stake_percent": 6.2409, "filed_stake_percent": 10.0}, until=None, owner=PERSON)
    assert _rows() == [("2023-12-31", 10.0, False), ("2026-11-02", 6.2409, True)]


def test_the_statement_it_replaced_keeps_its_own_number_in_the_history(pair):
    """An earlier scrape had divided the older statement; this one reads the
    newer, whose class has ended since."""
    _write({"stake_percent": 7.0, "filed_stake_percent": 11.2, "shares_outstanding": 205_100_000, "denominator_date": "2026-11-02"},
           accession=OLD, file_date="2023-02-10", event_date="2022-12-31", shares=14_357_000)
    with one_statement_per_run():
        _write()
        assert close_at_class_end(ISSUER, [END]) == 1
    _states(pair, FILED)
    assert _rows() == [("2022-12-31", 11.2, False), A]


@pytest.mark.parametrize("by_its_edge", [True, False])
def test_a_newer_spell_of_the_pair_keeps_its_figure_its_claim_and_its_rows(pair, by_its_edge):
    _write()
    pair.run_command("MATCH ()-[r:OWNS]->() SET r.until = $d, r.until_reason = $why", {"d": END["date"], "why": CLASS_ENDED})
    later = {"stake_percent": 9.7514, "filed_stake_percent": 10.0, "shares_outstanding": 205_100_000, "denominator_date": "2026-11-02"}
    _write(later, accession=NEWER, file_date="2026-05-08", event_date="2026-03-31", since_date="2026-05-08", shares=20_000_000)
    old, new = _edges(pair)
    assert _figure(old) == DIVIDED and _figure(new) == later                    # as it stood before findings item 480
    [rid] = [r["rid"] for r in pair.run_sql("SELECT @rid AS rid FROM OWNS WHERE until IS NOT NULL")]
    settle_ended(rid, END["date"]) if by_its_edge else settle_pair(HOLDER, ISSUER, END["date"])
    old, new = _edges(pair)
    assert _figure(old) == FILED and _figure(new) == later and _figure(_claim(pair))["stake_percent"] == 9.7514
    assert _rows() == [("2023-12-31", 16.2, False), ("2026-03-31", 10.0, False), ("2026-11-02", 9.7514, True)]


def test_the_holders_exit_read_on_its_own_side(pair):
    _write()
    # its later amendment reports no position: the last one it did, with the day it ended
    _write(FILED, source_url=_url(STATEMENT, cik=20), until="2025-05-14", filed_figure_only=True)
    _states(pair, FILED, until="2025-05-14")
    assert _rows() == []


@pytest.mark.parametrize("in_a_run", [True, False])
@pytest.mark.parametrize("before", [(), ((dict(FILED, stake_percent=8.0), dict(accession=OLD, file_date="2023-02-10", event_date="2022-12-31",
                                                                               shares=10_240_000)),)])
def test_an_exit_the_issuers_scrape_finds_later(pair, in_a_run, before):
    """Divided as a holding of today at the last reading; now the holder has reported that it left, and the last
    statement with a position is written as it was filed."""
    for figure, over in before:
        _write(figure, **over)
    _write()
    was = _rows()
    assert was[-2:] == [("2023-12-31", 16.2, False), ("2026-11-02", 10.1102, True)]
    with one_statement_per_run() if in_a_run else nullcontext():
        _write(FILED, until="2025-05-14")
    _states(pair, FILED, until="2025-05-14")
    assert _rows() == (was[:-1] if before else [])


A, A_DIVIDED = ("2023-12-31", 16.2, False), ("2026-11-02", 10.1102, True)


@pytest.mark.parametrize("figure, over, rows", [
    # the holder's next statement, before the total and after it
    (dict(FILED, stake_percent=9.0), dict(accession=NEWER, file_date="2026-05-08", event_date="2026-03-31"),
     [A, ("2026-03-31", 9.0, False)]),
    (dict(FILED, stake_percent=16.2), dict(accession=NEWER, file_date="2026-12-08", event_date="2026-11-30"),
     [A, A_DIVIDED, ("2026-11-30", 16.2, False)]),
    # an amendment that corrects something else: its day and its number are there
    (FILED, dict(accession=NEWER, file_date="2024-03-01"), [A]),
    # an older total is the one that counts now
    (dict(DIVIDED, stake_percent=10.5, shares_outstanding=197_485_714, denominator_date="2026-10-20"), {}, [A, ("2026-10-20", 10.5, True)])])
def test_a_figure_of_after_the_row_that_is_written_goes(pair, figure, over, rows):
    _write()
    assert _rows() == [A, A_DIVIDED]
    _write(figure, **over)
    assert _rows() == rows


def test_the_same_statement_read_with_another_number(pair):
    _write(FILED)
    _write(dict(FILED, stake_percent=15.2))
    assert sorted(_rows()) == [("2023-12-31", 15.2, False), A]


def test_what_the_holder_stated_later_stays_when_an_older_statement_is_written(pair):
    """Its other schedule, of another day: a 13D of before the 13G has a series of its own claims in the pair's."""
    _write(FILED)
    _write(dict(FILED, stake_percent=9.0), accession=NEWER, file_date="2026-05-08", event_date="2026-03-31")
    [own] = pair.run_command("MATCH (h:StakeHistory {as_of: '2026-03-31'}) RETURN h")
    stake_history.record_rows([dict(own, id="older", as_of="2025-06-30", stake_percent=12.0, previous_percent=16.2)])
    assert _rows() == [A, ("2025-06-30", 12.0, False), ("2026-03-31", 9.0, False)]


def test_a_holder_that_states_what_a_total_had_come_to_has_said_it(pair):
    """Its own number of the total's day is a statement of its own, which the
    timeline goes by; a recalculated one is not."""
    _write()
    _write(dict(DIVIDED, stake_percent=12.0, shares_outstanding=172_800_000, denominator_date="2026-11-20"))
    _write(dict(FILED, stake_percent=10.1102), accession=NEWER, file_date="2026-12-08", event_date="2026-11-02")
    assert sorted(_rows()) == [A, ("2026-11-02", 10.1102, False), A_DIVIDED]


def test_what_a_dead_person_held_read_again_on_the_issuers_side(pair):
    _write(owner=PERSON, owner_label="Person")
    assert close_passed_to_estate(ISSUER, "0000000040", {"day": "2025-03-31", "url": END["url"]}) == 1
    _states(pair, FILED, owner=PERSON)
    _write(owner=PERSON, owner_label="Person")
    _states(pair, FILED, owner=PERSON)
    assert _rows() == []


def test_a_company_dissolved(pair):
    from app.dissolution import end_at_dissolution
    _write()
    # … and a holder whose count holds shares not issued yet: 12,787,200 are 9.99 % of 128,000,000, 8,000,000 are held
    _write(dict(FILED, stake_percent=9.99, held_shares=8_000_000, held_percent=3.9005), owner=PERSON, owner_label="Person", shares=12_787_200)
    pair.run_command("MATCH (e:Entity {id: $i}) SET e.dissolved_on = '2025-03-31'", {"i": ISSUER})
    assert end_at_dissolution(ISSUER)["closed"] == 2
    _states(pair, FILED)
    [edge] = _edges(pair, PERSON)
    assert (edge["stake_percent"], edge["held_percent"]) == (9.99, 6.4928)
    assert _rows() == []


def test_a_holding_closed_by_hand(pair):
    from app.routers.relationships import close_owns_relationship
    _write()
    close_owns_relationship(HOLDER, ISSUER, END["date"], {})
    _states(pair, FILED)
    assert _rows() == []


def test_a_filing_groups_part_of_the_class(pair):
    _write(dict(DIVIDED, stake_percent=None, bloc_percent=19.8, filed_stake_percent=31.7), owner=GROUP, owner_label="VotingGroup",
           shares=None, voting_shares=40_576_000, filing_type="13D/A")
    [rid] = [r["rid"] for r in pair.run_sql("SELECT @rid AS rid FROM OWNS")]
    end_holding(rid, END["date"], CLASS_ENDED, END["url"])
    [edge] = _edges(pair, GROUP)
    assert (edge["bloc_percent"], edge.get("stake_percent"), edge["ownership_type"]) == (31.7, None, "controlling")
    assert _figure(edge) == {**FILED, "stake_percent": None}
    claim = _claim(pair, GROUP)
    assert (claim["bloc_percent"], claim["shares_outstanding"], claim.get("denominator_date")) == (31.7, 128_000_000, None)


def test_a_groups_part_by_a_total_of_before_the_end(pair):
    """An earlier scrape divided it by one; the history keeps no rows of a group, the claim of before the run knows it."""
    def write(bloc, total, day):
        _write({"stake_percent": None, "bloc_percent": bloc, "filed_stake_percent": 31.7, "shares_outstanding": total, "denominator_date": day},
               owner=GROUP, owner_label="VotingGroup", shares=None, voting_shares=40_576_000, filing_type="13D/A")
    write(31.1166, 130_400_000, "2025-02-10")
    with one_statement_per_run():
        write(19.8, 205_100_000, "2026-11-02")
        assert close_at_class_end(ISSUER, [END]) == 1
    [edge] = _edges(pair, GROUP)
    assert (edge["bloc_percent"], edge["filed_stake_percent"], edge["denominator_date"]) == (31.1166, 31.7, "2025-02-10")
    assert (_claim(pair, GROUP)["bloc_percent"], _claim(pair, GROUP)["denominator_date"]) == (31.1166, "2025-02-10")


def test_the_shares_held_behind_a_cap(pair):
    capped = dict(FILED, stake_percent=9.99, held_shares=8_000_000, held_percent=3.9005)
    _write(capped, shares=12_787_200)
    [rid] = [r["rid"] for r in pair.run_sql("SELECT @rid AS rid FROM OWNS")]
    end_holding(rid, END["date"], CLASS_ENDED, END["url"])
    [edge] = _edges(pair)
    # 12,787,200 are 9.99 % of 128,000,000, of which 4,787,200 are not issued
    assert (edge["stake_percent"], edge["held_shares"], edge["held_percent"]) == (9.99, 8_000_000, 6.4928)
