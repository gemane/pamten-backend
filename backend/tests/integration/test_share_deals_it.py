"""The deals a company reported as completed, on its node and on its timeline
(`app/scraper/sec_deals.py`, `app/share_deals.py`; findings items 257 and
309), against a real ArcadeDB. EDGAR is the outside world: what the reader
returns is given. Skyworks after Qorvo, and a company whose total hardly moved."""
import pytest

from app.db.arcadedb import run_sql

pytestmark = pytest.mark.integration

SWKS, QUIET, NO_CIK, OMC = "sec:0000004127", "sec:0000000002", "lei:NOCIK", "sec:0000029989"
QORVO = "2026-10-05|share_merger|0001604778|Qorvo, Inc.|https://www.sec.gov/x-index.htm"


def _history(to_id, filed, now, total):
    for stake, previous, as_of, restated in ((filed, None, "2026-09-30", False), (now, filed, "2026-10-30", True)):
        run_sql("INSERT INTO StakeHistory SET from_id = 'h:1', to_id = :to, source_id = 'sec-edgar', stake_percent = :s, "
                "previous_percent = :p, as_of = :d, filing_type = '13G', restated = :r, shares_outstanding = :t, "
                "share_class = :c, recorded_at = '2026-11-01T00:00:00+00:00'",
                {"to": to_id, "s": stake, "p": previous, "d": as_of, "r": restated,
                 "t": total if restated else None, "c": "Common Stock" if restated else None})


@pytest.fixture
def graph(it_db, monkeypatch):
    it_db.run_command(f"CREATE (:Entity {{id: '{SWKS}', name: 'Skyworks Solutions, Inc.', type: 'company', sec_cik: '0000004127'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{QUIET}', name: 'Quiet Corp', type: 'company', sec_cik: '0000000002'}})")
    it_db.run_command(f"CREATE (:Entity {{id: '{NO_CIK}', name: 'No Filer SA', type: 'company'}})")
    _history(SWKS, 7.0, 4.485, 234854620)         # + 56 %
    _history(QUIET, 7.3, 7.1, 52000000)           # + 3 %
    _history(NO_CIK, 9.0, 5.0, 1000000)
    asked = []

    def completed(cik, after, until):
        asked.append((cik, after, until))
        return [QORVO]
    monkeypatch.setattr("app.scraper.sec_deals.completed", completed)
    return asked


def _holding(it_db, to_id, filed, now, statement="2025-09-30", total_day="2026-10-20", until="null"):
    """An open 13G holding as the SEC writer leaves a recalculated one — and no history row:
    under 5 % on both sides is no material change."""
    it_db.run_command("MERGE (:Entity {id: 'h:small', name: 'Small Holder LP', type: 'company'})")
    it_db.run_command(
        f"MATCH (o:Entity {{id: 'h:small'}}), (e:Entity {{id: '{to_id}'}}) CREATE (o)-[:OWNS {{source_id: 'sec-edgar', "
        f"filing_type: '13G', stake_percent: {now}, filed_stake_percent: {filed}, event_date: '{statement}', "
        f"source_date: '2025-11-10', denominator_date: '{total_day}', until: {until}}}]->(e)")


def _stored(entity_id):
    return run_sql("SELECT sec_deals FROM Entity WHERE id = :id", {"id": entity_id})[0].get("sec_deals")


def test_only_the_issuer_whose_total_rose_is_asked_and_written(graph):
    from app.scraper import sec_deals
    res = sec_deals.mark_all()
    assert graph == [("0000004127", "2026-09-30", "2026-10-30")]
    assert _stored(SWKS) == [QORVO] and _stored(QUIET) is None and _stored(NO_CIK) is None
    assert {k: res[k] for k in ("issuers", "risen", "mergers", "completions", "set", "kept", "cleared", "failed")} == \
        {"issuers": 2, "risen": 1, "mergers": 1, "completions": 0, "set": 1, "kept": 0, "cleared": 0, "failed": 0}
    assert res["lines"] == ["Skyworks Solutions, Inc.: 2026-10-05 merger with Qorvo, Inc. "
                            "(statements from 2026-09-30, total of 2026-10-30)"]
    # a second run changes nothing
    again = sec_deals.mark_all()
    assert (again["set"], again["kept"], again["lines"]) == (0, 1, []) and _stored(SWKS) == [QORVO]


def test_a_dry_run_writes_nothing(graph):
    from app.scraper import sec_deals
    res = sec_deals.mark_all(dry_run=True)
    assert res["set"] == 1 and _stored(SWKS) is None


def test_only_one_issuer(graph):
    from app.scraper import sec_deals
    assert sec_deals.mark_all(only=QUIET)["issuers"] == 1 and graph == []


def test_a_list_whose_rise_is_gone_is_cleared(graph):
    from app.scraper import sec_deals
    run_sql("UPDATE Entity SET sec_deals = :v WHERE id = :id", {"v": [QORVO], "id": QUIET})
    run_sql("DELETE FROM StakeHistory WHERE to_id = :id", {"id": QUIET})        # found through its list alone
    res = sec_deals.mark_all()
    assert _stored(QUIET) is None and res["cleared"] == 1
    assert "Quiet Corp: cleared, its share total no longer stands a quarter above" in res["lines"]


def test_an_issuer_edgar_does_not_answer_for_keeps_what_it_had(graph, monkeypatch):
    from app.scraper import sec_deals
    run_sql("UPDATE Entity SET sec_deals = :v WHERE id = :id", {"v": [QORVO], "id": SWKS})

    def lost(*a):
        raise OSError("request lost")
    monkeypatch.setattr("app.scraper.sec_deals.completed", lost)
    res = sec_deals.mark_all()
    assert res["failed"] == 1 and _stored(SWKS) == [QORVO]


def test_the_timeline_tells_the_rise_and_the_merger_beside_the_total(graph):
    from app.routers.relationships import _stake_crossing_events
    from app.scraper import sec_deals
    sec_deals.mark_all()
    (total,) = [e for e in _stake_crossing_events(SWKS) if e["kind"] == "share_total"]
    assert (total["shares_outstanding"], total["rise_percent"], total["statements_from"]) == (234854620, 56.1, "2026-09-30")
    assert total["deals"] == [{"day": "2026-10-05", "kind": "share_merger", "other_cik": "0001604778",
                               "other_name": "Qorvo, Inc.", "source_url": "https://www.sec.gov/x-index.htm"}]
    (quiet,) = [e for e in _stake_crossing_events(QUIET) if e["kind"] == "share_total"]
    assert (quiet["rise_percent"], quiet["deals"]) == (None, [])


def test_a_holding_recalculated_across_a_jump_is_enough_without_a_history_row(graph, it_db):
    # Omnicom after Interpublic: the holders at 5 % filed after the merger, one under 5 % before it
    from app.scraper import sec_deals
    it_db.run_command(f"CREATE (:Entity {{id: '{OMC}', name: 'Omnicom Group Inc.', type: 'company', sec_cik: '0000029989'}})")
    _holding(it_db, OMC, 4.9, 3.5)
    _holding(it_db, QUIET, 4.9, 4.6)                                   # + 7 %: nothing to ask about
    sec_deals.mark_all()
    assert ("0000029989", "2025-09-30", "2026-10-20") in graph and len(graph) == 2
    assert _stored(OMC) == [QORVO] and _stored(QUIET) is None


def test_the_window_spans_the_history_and_the_holdings(graph, it_db):
    from app.scraper import sec_deals
    _holding(it_db, SWKS, 4.9, 3.0, statement="2026-03-31", total_day="2026-11-04")
    sec_deals.mark_all(only=SWKS)
    assert graph == [("0000004127", "2026-03-31", "2026-11-04")]


def test_an_ended_holding_opens_no_window(graph, it_db):
    from app.scraper import sec_deals
    it_db.run_command(f"CREATE (:Entity {{id: '{OMC}', name: 'Omnicom Group Inc.', type: 'company', sec_cik: '0000029989'}})")
    _holding(it_db, OMC, 4.9, 3.5, until="'2026-11-01'")
    sec_deals.mark_all()
    assert len(graph) == 1 and _stored(OMC) is None
