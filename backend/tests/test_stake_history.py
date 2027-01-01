"""Stake history (app.stake_history): the dated statements a claim overwrote,
kept for holdings at or above 5 %.

Pure logic first (what counts as a change, which rows a write produces, the
crossings, the stake in force on a date), then the hooks with the SQL layer
mocked: every claim write path reads the stored claim BEFORE it upserts, the
rows ride in the same bulk script, the timeline tells only crossings, time
travel replaces the stake, the export gets its sheet. The real-database
behaviour is tests/integration/test_stake_history_it.py.
"""
from unittest.mock import patch

import pytest

from app import stake_history
from app.stake_history import (
    MATERIAL_PCT, changed, create_statements, crossings, figure_at_end, figure_on, material, rows_for,
    rows_for_batch, stakes_as_of, statement_date,
)

NOW = "2026-10-22T10:00:00+00:00"


def claim(stake, **kw):
    base = {"kind": "owns", "claim_key": "k1", "from_id": "br", "to_id": "ms", "source_id": "sec",
            "stake_percent": stake, "event_date": None, "source_date": "2025-02-13",
            "denominator_date": None, "filing_type": "13G/A", "source_url": "https://example.com/a",
            "first_seen_at": "2024-02-13T00:00:00Z"}
    base.update(kw)
    return base


# ── What counts ──────────────────────────────────────────────────────────────

class TestChange:
    @pytest.mark.parametrize("old,new,is_change", [
        (7.3, 7.3, False), (7.3, 7.30000001, False), (7.3, 6.1, True),
        (None, None, False), (None, 7.3, True), (7.3, None, True),
        ("7.3", 7.3, False), ("7.3", "6.1", True),
    ])
    def test_changed_is_none_aware_and_tolerant_of_float_noise(self, old, new, is_change):
        assert changed(old, new) is is_change

    @pytest.mark.parametrize("old,new,is_material", [
        (4.9, 4.99, False), (4.9, 5.0, True), (5.0, 4.9, True), (None, 5.0, True),
        (None, 4.9, False), (12.0, 30.0, True), (0, None, False),
    ])
    def test_material_means_one_side_at_or_above_the_line(self, old, new, is_material):
        assert material(old, new) is is_material
        assert MATERIAL_PCT == 5.0


class TestStatementDate:
    def test_the_date_of_event_beats_the_filing_date(self):
        assert statement_date({"event_date": "2025-06-30", "source_date": "2025-08-14"}) == "2025-06-30"

    def test_the_filing_date_when_no_event_date(self):
        assert statement_date({"event_date": None, "source_date": "2025-08-14T00:00:00Z"}) == "2025-08-14"

    def test_a_newer_denominator_dates_a_restated_stake(self):
        # a 13D/G stake re-divided by the issuer's newer class total is as of that total
        assert statement_date({"event_date": "2025-06-30", "denominator_date": "2026-05-02"}) == "2026-05-02"

    def test_an_older_denominator_changes_nothing(self):
        assert statement_date({"event_date": "2025-06-30", "denominator_date": "2024-05-02"}) == "2025-06-30"

    def test_nothing_dated_is_none(self):
        assert statement_date({}) is None


# ── Which rows a write produces ──────────────────────────────────────────────

class TestRowsFor:
    def test_a_first_statement_writes_nothing(self):
        assert rows_for(None, claim(7.3), had_history=False, now=NOW) == []

    def test_an_unchanged_stake_writes_nothing(self):
        assert rows_for(claim(7.3), claim(7.3), had_history=False, now=NOW) == []

    def test_a_change_below_the_line_writes_nothing(self):
        assert rows_for(claim(2.1), claim(3.4), had_history=False, now=NOW) == []

    def test_the_first_change_records_the_replaced_statement_and_the_new_one(self):
        old = claim(4.8, source_date="2024-02-13", filing_type="13G", source_url="https://example.com/13g")
        rows = rows_for(old, claim(7.3, source_date="2025-02-13"), had_history=False, now=NOW)
        assert [(r["stake_percent"], r["previous_percent"], r["as_of"]) for r in rows] == \
               [(4.8, None, "2024-02-13"), (7.3, 4.8, "2025-02-13")]
        assert rows[0]["filing_type"] == "13G" and rows[0]["source_url"] == "https://example.com/13g"
        assert rows[1]["filing_type"] == "13G/A"
        assert all(r["recorded_at"] == NOW for r in rows)
        assert rows[1]["from_id"] == "br" and rows[1]["to_id"] == "ms" and rows[1]["source_id"] == "sec"

    def test_a_later_change_records_only_the_new_statement(self):
        rows = rows_for(claim(7.3), claim(6.1, source_date="2025-08-14"), had_history=True, now=NOW)
        assert [(r["stake_percent"], r["previous_percent"], r["as_of"]) for r in rows] == [(6.1, 7.3, "2025-08-14")]

    def test_a_stake_appearing_where_none_was_stated_writes_one_row(self):
        # the old statement had no number: nothing to date, nothing to keep
        rows = rows_for(claim(None), claim(7.3), had_history=False, now=NOW)
        assert [(r["stake_percent"], r["previous_percent"]) for r in rows] == [(7.3, None)]

    def test_a_stake_withdrawn_is_kept_as_a_null_statement(self):
        rows = rows_for(claim(7.3), claim(None, source_date="2025-08-14"), had_history=True, now=NOW)
        assert [(r["stake_percent"], r["previous_percent"]) for r in rows] == [(None, 7.3)]

    def test_the_votes_alone_are_no_statement_of_a_stake(self):
        # findings item 481: beside a 13D/G that stands the issuer's table gives a holder's votes
        # (`write_table_voting_power`); the step to its figure is `takes_over`'s
        table = {"filing_type": "DEF 14A", "event_date": "2026-02-20"}
        votes, figure = claim(None, voting_power_pct=41.2, **table), claim(84.7, **table)
        for before, after in ((votes, figure), (figure, votes), (claim(4.9), votes)):
            for had in (False, True):
                assert rows_for(before, after, had_history=had, now=NOW) == []
        # next year's table gives another figure
        assert brief(rows_for(figure, claim(82.1, **{**table, "event_date": "2027-02-19"}), had_history=True, now=NOW)) == [
            (82.1, 84.7, "2027-02-19", False)]

    def test_an_undated_old_statement_falls_back_to_first_seen_then_today(self):
        old = claim(4.8, source_date=None, event_date=None)
        rows = rows_for(old, claim(7.3, source_date=None), had_history=False, now=NOW)
        assert rows[0]["as_of"] == "2024-02-13"       # first_seen_at
        assert rows[1]["as_of"] == NOW[:10]           # nothing dated at all

    def test_a_ceiling_is_kept_on_its_row(self):
        # findings item 291: "Less than 5%" — the row says the number is a ceiling
        rows = rows_for(claim(7.3), claim(5.0, source_date="2025-08-14", stake_is_upper_bound=True), had_history=False, now=NOW)
        assert [(r["stake_percent"], r["stake_is_upper_bound"]) for r in rows] == [(7.3, None), (5.0, True)]
        back = rows_for(claim(5.0, stake_is_upper_bound=True), claim(6.1, source_date="2025-08-14"), had_history=False, now=NOW)
        assert [(r["stake_percent"], r["stake_is_upper_bound"]) for r in back] == [(5.0, True), (6.1, None)]

    def test_only_owns_claims(self):
        assert rows_for(claim(7.3, kind="role"), claim(9.0, kind="role"), had_history=False, now=NOW) == []


# ── Crossings and the stake in force ─────────────────────────────────────────

def row(stake, previous, as_of, src="sec", frm="br", to="ms"):
    return {"from_id": frm, "to_id": to, "source_id": src, "stake_percent": stake,
            "previous_percent": previous, "as_of": as_of, "recorded_at": NOW}


class TestCrossings:
    def test_reaching_and_dropping_below_the_line(self):
        out = crossings([row(4.8, None, "2024-01-01"), row(7.3, 4.8, "2025-01-01"),
                         row(9.0, 7.3, "2025-06-30"), row(3.0, 9.0, "2026-01-01")])
        assert [(c["as_of"], c["crossing"]) for c in out] == [("2025-01-01", "reached"), ("2026-01-01", "dropped")]

    def test_a_first_statement_is_not_a_crossing(self):
        # before it the stake was unknown, not below
        assert crossings([row(7.3, None, "2025-01-01")]) == []

    def test_a_withdrawn_stake_is_not_a_crossing(self):
        assert crossings([row(None, 7.3, "2025-01-01")]) == []

    def test_exactly_five_counts_as_reached(self):
        assert crossings([row(5.0, 4.99, "2025-01-01")])[0]["crossing"] == "reached"

    def test_less_than_five_is_below_the_line(self):
        # findings item 291: Columbia Wanger's closing 13G/A on Pool says "Less than 5%"
        bound = {**row(5.0, 7.3, "2015-02-10"), "stake_is_upper_bound": True}
        assert [(c["as_of"], c["crossing"]) for c in crossings([row(7.3, None, "2014-02-11"), bound])] == [
            ("2015-02-10", "dropped")]
        assert crossings([row(7.3, None, "2014-02-11"), row(5.0, 7.3, "2015-02-10")]) == []     # 5.0 as a figure: still at it
        # … and the next statement is measured from under the line
        back = crossings([row(7.3, None, "2014-02-11"), bound, row(5.0, 5.0, "2016-02-10")])
        assert [c["crossing"] for c in back] == ["dropped", "reached"]
        # a ceiling above the line says nothing about the line
        assert crossings([row(12.0, None, "2014-02-11"), {**row(10.0, 12.0, "2015-02-10"), "stake_is_upper_bound": True}]) == []
        assert crossings([row(4.0, None, "2014-02-11"), {**row(5.0, 4.0, "2015-02-10"), "stake_is_upper_bound": True}]) == []

    def test_what_the_issuers_table_says_is_none(self):
        # findings item 481: the holder has reported nothing, and the next report is measured from their own last one
        table = {**row(84.7, 4.9, "2026-02-20"), "filing_type": "DEF 14A"}
        rows = [row(6.0, None, "2023-01-01"), row(4.9, 6.0, "2024-01-01"), table, row(5.2, 84.7, "2026-11-01")]
        assert [(c["as_of"], c["crossing"]) for c in crossings(rows)] == [("2024-01-01", "dropped"), ("2026-11-01", "reached")]


class TestStakesAsOf:
    ROWS = [row(7.3, 4.8, "2025-02-13"), row(4.8, None, "2024-02-13"), row(6.1, 7.3, "2025-08-14")]

    def test_the_latest_statement_on_or_before_the_date(self):
        assert stakes_as_of(self.ROWS, "2025-06-30")[("br", "ms", "sec")] == {"stake_percent": 7.3, "as_of": "2025-02-13"}
        assert stakes_as_of(self.ROWS, "2025-02-13")[("br", "ms", "sec")]["stake_percent"] == 7.3

    def test_before_the_first_statement_the_earliest_one(self):
        # what the edge showed before the table existed — never "unknown"
        assert stakes_as_of(self.ROWS, "2020-01-01")[("br", "ms", "sec")] == {"stake_percent": 4.8, "as_of": "2024-02-13"}

    def test_after_the_last_the_last(self):
        assert stakes_as_of(self.ROWS, "2026-12-31")[("br", "ms", "sec")]["stake_percent"] == 6.1

    def test_sources_are_separate_series(self):
        rows = self.ROWS + [row(10.0, 20.0, "2025-01-01", src="gleif")]
        out = stakes_as_of(rows, "2025-06-30")
        assert out[("br", "ms", "gleif")]["stake_percent"] == 10.0
        assert out[("br", "ms", "sec")]["stake_percent"] == 7.3

    def test_the_class_a_statement_is_of(self):
        # where the issuer's table took its place the two rows may be of two classes (findings item 481)
        rows = [{**row(4.9, None, "2023-12-31"), "share_class": "Class A"}, {**row(84.7, 4.9, "2026-02-20"), "share_class": "Class B"}]
        key = ("br", "ms", "sec")
        assert [stakes_as_of(rows, day)[key].get("share_class") for day in ("2025-06-30", "2026-06-30")] == ["Class A", "Class B"]
        # … a recalculated one is of the class its statement was about, and one written before rows named theirs says nothing
        assert stakes_as_of([{**rows[0], "restated": True}], "2025-06-30")[key]["share_class"] == "Class A"
        assert "share_class" not in stakes_as_of([row(4.9, None, "2023-12-31")], "2025-06-30")[key]


class TestTakesOver:
    """The step from a holder's report to the row of the issuer's own table that stands in its place (findings item 481)."""
    FILING = "https://www.sec.gov/Archives/edgar/data/10/000000001024000001/0000000010-24-000001-index.htm"
    REPORT = claim(4.9, event_date="2023-12-31", source_date="2024-02-09", share_class="Class A", source_url=FILING)
    TABLE = claim(84.7, claim_key="k2", filing_type="DEF 14A", event_date="2026-02-20", source_date="2026-04-24", share_class="Class B")
    BOTH = [("2023-12-31", 4.9, None, "Class A"), ("2026-02-20", 84.7, None, "Class B")]

    @pytest.fixture
    def series(self, monkeypatch):
        """The rows of the pair, a list in the place of the table."""
        rows: list[dict] = []

        def run_sql(query, params=None):
            if query.startswith("DELETE FROM "):
                rows[:] = [r for r in rows if r["rid"] != query.removeprefix("DELETE FROM ")]
            elif query.startswith("CREATE VERTEX"):
                rows.append({"rid": f"#1:{id(params)}-{len(rows)}", **{k[3:].rsplit("__", 1)[0]: v for k, v in params.items()}})
            return [dict(r) for r in rows]
        monkeypatch.setattr("app.db.arcadedb.run_sql", run_sql)

        def take(there=(), statement=self.REPORT, another_class=True):
            rows[:] = [{"rid": f"#0:{n}", "source_url": self.FILING, "share_class": "Class A", **r} for n, r in enumerate(there)]
            read = []
            for _ in range(2):
                stake_history.takes_over(statement, self.TABLE, another_class)
                read.append(sorted((r["as_of"], r["stake_percent"], r["previous_percent"], r["share_class"]) for r in rows))
            assert read[0] == read[1]                              # the table read again changes nothing
            return read[0]
        return take

    def test_both_are_in_the_series_once(self, series):
        assert series() == self.BOTH
        # the same shares: the table's row says what the percentage was before
        assert series(another_class=False) == [self.BOTH[0], ("2026-02-20", 84.7, 4.9, "Class B")]

    @pytest.mark.parametrize("there", [
        [row(6.0, None, "2022-12-31"), row(4.9, 6.0, "2023-12-31")],
        [row(4.9, None, "2023-12-31")],
        [row(84.7, 4.9, "2025-02-20")],                            # the same figure of another day is another statement
    ])
    def test_what_is_there_stays(self, series, there):
        kept = [(r["as_of"], r["stake_percent"], r["previous_percent"], "Class A") for r in there]
        assert series(there) == sorted({*kept, *(b for b in self.BOTH if b[:2] not in {k[:2] for k in kept})})

    def test_no_recalculation_stands_after_the_table(self, series):
        filed, again = row(4.9, None, "2023-12-31"), {"restated": True, "source_url": self.FILING}
        there = [filed, {**row(4.7, 4.9, "2025-11-01"), **again}, {**row(5.2, 4.7, "2026-11-01"), **again}]
        # the report still reads what a total of November 2026 made of it: a day after the table's shows the table's
        moved = {**self.REPORT, "stake_percent": 5.2, "denominator_date": "2026-11-01"}
        assert [r[:2] for r in series(there, moved)] == [("2023-12-31", 4.9), ("2025-11-01", 4.7), ("2026-02-20", 84.7)]
        # … or as filed again, its own row kept though nothing else is left beside it
        for rows in (there, [filed, there[2]], [filed, there[1]]):
            assert [r[:2] for r in series(rows)] == [("2023-12-31", 4.9), ("2026-02-20", 84.7)]


class TestCreateStatements:
    def test_one_create_per_row_with_prefixed_parameters(self):
        params = {}
        stmts = create_statements([row(7.3, 4.8, "2025-02-13"), row(6.1, 7.3, "2025-08-14")], params)
        assert len(stmts) == 2 and all(s.startswith("CREATE VERTEX StakeHistory SET ") for s in stmts)
        assert params["sh_stake_percent__0"] == 7.3 and params["sh_previous_percent__1"] == 7.3
        assert "as_of = :sh_as_of__1" in stmts[1] and stmts[1].endswith(";")


# ── The hooks, SQL mocked ─────────────────────────────────────────────────────

def sql_recorder(stored: dict | None = None, history_count: int = 0):
    """A run_sql that answers the pre-read with `stored` and the history count,
    and records every statement."""
    calls = []

    def fake(sql, params=None, **_kw):
        calls.append((sql, params or {}))
        if "FROM Claim WHERE claim_key IN" in sql:
            return [stored] if stored and stored["claim_key"] in (params or {}).get("keys", []) else []
        if "count(*) AS n FROM StakeHistory" in sql:
            return [{"n": history_count}]
        return []
    return fake, calls


class TestRowsForBatch:
    def test_reads_the_stored_claims_once_and_asks_for_history_only_on_a_change(self):
        fake, calls = sql_recorder(stored=claim(4.8, source_date="2024-02-13"))
        with patch("app.db.arcadedb.run_sql", fake):
            rows = rows_for_batch([claim(7.3), claim(50.0, claim_key="other", from_id="x")])
        assert [(r["stake_percent"], r["previous_percent"]) for r in rows] == [(4.8, None), (7.3, 4.8)]
        pre_reads = [c for c in calls if "FROM Claim WHERE claim_key IN" in c[0]]
        assert len(pre_reads) == 1 and sorted(pre_reads[0][1]["keys"]) == ["k1", "other"]
        assert sum("count(*) AS n FROM StakeHistory" in c[0] for c in calls) == 1

    def test_an_unchanged_batch_asks_nothing_more(self):
        fake, calls = sql_recorder(stored=claim(7.3))
        with patch("app.db.arcadedb.run_sql", fake):
            assert rows_for_batch([claim(7.3)]) == []
        assert not any("StakeHistory" in c[0] for c in calls)

    def test_existing_history_means_no_replaced_statement_row(self):
        fake, _ = sql_recorder(stored=claim(7.3), history_count=2)
        with patch("app.db.arcadedb.run_sql", fake):
            rows = rows_for_batch([claim(6.1)])
        assert [(r["stake_percent"], r["previous_percent"]) for r in rows] == [(6.1, 7.3)]

    def test_a_twin_later_in_the_batch_compares_to_the_first(self):
        fake, calls = sql_recorder(stored=claim(4.8))
        with patch("app.db.arcadedb.run_sql", fake):
            rows = rows_for_batch([claim(7.3), claim(7.3)])
        assert len(rows) == 2                      # the pair for the first change, nothing for the twin
        assert sum("count(*) AS n FROM StakeHistory" in c[0] for c in calls) == 1

    def test_non_owns_and_keyless_claims_are_ignored(self):
        fake, calls = sql_recorder()
        with patch("app.db.arcadedb.run_sql", fake):
            assert rows_for_batch([claim(7.3, kind="role"), claim(7.3, claim_key=None)]) == []
        assert calls == []

    def test_a_failed_pre_read_writes_no_history_and_raises_nothing(self):
        def boom(*a, **k):
            raise RuntimeError("db away")
        with patch("app.db.arcadedb.run_sql", boom):
            assert rows_for_batch([claim(7.3)]) == []


class TestRecordClaimHook:
    def test_the_stored_stake_is_read_before_the_upsert_and_the_rows_written_after(self):
        from app.claims import KIND_OWNS, owns_claim_key, record_claim
        key = owns_claim_key("br", "ms", "sec", "13G/A")           # the 13D/G family's claim (2026-10-26)
        fake, calls = sql_recorder(stored=claim(4.8, claim_key=key, source_date="2024-02-13"))
        with patch("app.db.arcadedb.run_sql", fake):
            record_claim(kind=KIND_OWNS, from_id="br", to_id="ms", source_id="sec",
                         stake_percent=7.3, source_date="2025-02-13", filing_type="13G/A")
        verbs = [c[0].split()[0] + (" claim" if "FROM Claim WHERE claim_key IN" in c[0] else
                                    " history" if "StakeHistory" in c[0] else "") for c in calls]
        # … each statement's row after a look at what is there (`_make_room`)
        assert verbs == ["SELECT claim", "SELECT history", "UPDATE", *["SELECT history", "CREATE history"] * 2]
        creates = [c[1] for c in calls if c[0].startswith("CREATE VERTEX StakeHistory")]
        assert [(p["sh_stake_percent__0"], p["sh_previous_percent__0"]) for p in creates] == [(4.8, None), (7.3, 4.8)]

    def test_a_role_claim_never_touches_the_history(self):
        from app.claims import KIND_ROLE, record_claim
        fake, calls = sql_recorder()
        with patch("app.db.arcadedb.run_sql", fake):
            record_claim(kind=KIND_ROLE, from_id="p", to_id="ms", source_id="sec", role="CEO")
        assert [c[0].split()[0] for c in calls] == ["UPDATE"]


class TestBulkHooks:
    def test_the_bulk_writer_appends_the_rows_to_its_claim_script(self):
        from app.claims import KIND_OWNS, claim_key
        from app.scraper.bulk_import import _BatchWriter
        key = claim_key(KIND_OWNS, "e1", "e2", "gleif")
        fake, _ = sql_recorder(stored=claim(60.0, claim_key=key, from_id="e1", to_id="e2", source_id="gleif"))
        scripts = []
        with patch("app.db.arcadedb.run_sql", fake), \
             patch("app.scraper.bulk_import.run_sqlscript",
                   side_effect=lambda script, params=None: scripts.append((script, params))):
            b = _BatchWriter(batch_size=100)
            b.owns("e1", "Entity", "e2", {"stake_percent": 75.0, "source_id": "gleif", "source_date": "2026-10-01"})
            b.flush()
        claim_script = next(s for s, _ in scripts if "UPDATE Claim" in s)
        assert claim_script.count("CREATE VERTEX StakeHistory") == 2
        assert claim_script.index("UPDATE Claim") < claim_script.index("CREATE VERTEX StakeHistory")

    def test_the_psc_refresh_appends_the_rows_to_its_update_script(self):
        from types import SimpleNamespace
        from app.claims import KIND_OWNS, claim_key
        from app.scraper.ch_psc_incremental import _PscEdgeWriter
        key = claim_key(KIND_OWNS, "p1", "gb-coh:1", "ch-psc")
        fake, _ = sql_recorder(stored=claim(25.0, claim_key=key, from_id="p1", to_id="gb-coh:1", source_id="ch-psc"))
        mapped = SimpleNamespace(
            owner_id="p1", owner_label="Person", company_id="gb-coh:1", self_link="/l/1",
            edge_props={"stake_percent": 50.0, "source_id": "ch-psc", "source_date": "2026-10-01",
                        "since": "2016-04-06", "since_basis": "register_start", "psc_self_link": "/l/1"})
        scripts = []
        with patch("app.db.arcadedb.run_sql", fake), \
             patch("app.scraper.ch_psc_incremental._flush_script",
                   side_effect=lambda script, params: scripts.append(script)):
            _PscEdgeWriter()._flush_updates([mapped])
        assert scripts and scripts[0].count("CREATE VERTEX StakeHistory") == 2
        assert "UPDATE Claim" in scripts[0]


# ── The readers ───────────────────────────────────────────────────────────────

class TestTimelineCrossings:
    ROWS = [row(4.8, None, "2024-02-13"), row(7.3, 4.8, "2025-02-13"), row(9.0, 7.3, "2025-06-30"),
            row(100.0, 40.0, "2020-01-01", src="gleif", frm="ms", to="li")]

    def test_only_the_crossings_reach_the_timeline_with_their_party(self, client, fake_db, monkeypatch):
        fake_db.queue([], [], [])
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: self.ROWS)
        monkeypatch.setattr("app.timeline.nodes_by_id",
                            lambda ids: {"br": {"id": "br", "name": "BlackRock"}})
        events = client.get("/v1/relationships/history/ms").json()
        stakes = [e for e in events if e["kind"].startswith("stake_")]
        assert len(stakes) == 1
        e = stakes[0]
        assert e["kind"] == "stake_reached" and e["direction"] == "in"
        assert e["party"]["name"] == "BlackRock" and e["since"] == "2025-02-13"
        assert (e["stake_percent"], e["previous_percent"], e["source_id"]) == (7.3, 4.8, "sec")

    def test_an_outbound_crossing_names_the_holding(self, client, fake_db, monkeypatch):
        fake_db.queue([], [], [])
        monkeypatch.setattr("app.stake_history.history_for_entity",
                            lambda eid: [row(3.0, 7.0, "2025-01-01", frm="ms", to="li")])
        monkeypatch.setattr("app.timeline.nodes_by_id", lambda ids: {})
        e = [e for e in client.get("/v1/relationships/history/ms").json() if e["kind"].startswith("stake_")][0]
        assert e["kind"] == "stake_dropped" and e["direction"] == "out" and e["party"] == {"id": "li"}

    def test_an_unreadable_table_leaves_the_timeline_standing(self, client, fake_db, monkeypatch):
        fake_db.queue([], [], [])
        def boom(eid):
            raise RuntimeError("no such type")
        monkeypatch.setattr("app.stake_history.history_for_entity", boom)
        r = client.get("/v1/relationships/history/ms")
        assert r.status_code == 200 and r.json() == []


class TestStakeHistoryEndpoint:
    def test_rows_come_newest_first_with_the_source_named(self, client, monkeypatch):
        monkeypatch.setattr("app.stake_history.history_for_pair",
                            lambda f, t: [row(7.3, 4.8, "2025-02-13"), row(4.8, None, "2024-02-13")])
        monkeypatch.setattr("app.routers.relationships._source_names", lambda: {"sec": "SEC EDGAR"})
        monkeypatch.setattr("app.merged_ids.resolve_current_id", lambda session, i: i)
        r = client.get("/v1/relationships/stake-history", params={"from_id": "br", "to_id": "ms"})
        assert r.status_code == 200
        assert [(x["as_of"], x["source_name"]) for x in r.json()] == [("2025-02-13", "SEC EDGAR"), ("2024-02-13", "SEC EDGAR")]

    @pytest.mark.parametrize("titles, named", [
        (("Class A common stock, $0.0001 par value", "CLASS B COMMON STOCK"), ["Class A", "Class B"]),
        (("Common Stock, par value $0.01", "Class B", None), ["Common Stock", "Class B", None]),
        (("Class A Common Stock", "Class A", "CL A"), None),
        (("Common Stock", None), None), ((None, None), None), (("Common Stock", "Ordinary Shares"), None),
    ])
    def test_a_row_names_its_class_where_they_are_of_several(self, monkeypatch, titles, named):
        # findings item 481: the last report on Class A, then the issuer's table with what they have of Class B
        rows = [{**row(10.0 + n, None, f"202{n}-02-13"), "share_class": t} for n, t in enumerate(titles)]
        monkeypatch.setattr("app.db.arcadedb.run_sql", lambda q, p: rows)
        out = stake_history.history_for_pair("br", "ms")
        assert [r["stake_percent"] for r in out] == [10.0 + n for n in reversed(range(len(titles)))]
        assert [r.get("of_class", "-") for r in reversed(out)] == (named or ["-"] * len(titles))

    def test_both_ids_are_required(self, client):
        assert client.get("/v1/relationships/stake-history", params={"from_id": "br"}).status_code == 422


class TestTimeTravelStake:
    def test_the_stake_on_the_date_replaces_the_edges_where_history_exists(self, monkeypatch):
        from app.profile import _attach_stake_history
        rows = [row(4.8, None, "2024-02-13"), row(7.3, 4.8, "2025-02-13"),
                row(100.0, 40.0, "2020-01-01", src="gleif", frm="ms", to="li")]
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: rows)
        owners = [{"owner": {"id": "br"}, "relationship": {"stake_percent": 7.3, "source_id": "sec"}},
                  {"owner": {"id": "vg"}, "relationship": {"stake_percent": 8.0, "source_id": "sec"}}]
        subs = [{"entity": {"id": "li"}, "relationship": {"stake_percent": 100.0, "source_id": "gleif"}}]
        _attach_stake_history("ms", owners, subs, "2024-12-31")
        assert owners[0]["relationship"] == {"stake_percent": 4.8, "source_id": "sec", "stake_as_of": "2024-02-13",
                                             "stake_history": True}
        assert owners[1]["relationship"] == {"stake_percent": 8.0, "source_id": "sec"}      # no history: the edge's
        # the one row for the holding says 100 % as of 2020 (40 % before it): on a
        # later day that statement is the one in force
        assert subs[0]["relationship"]["stake_percent"] == 100.0 and subs[0]["relationship"]["stake_as_of"] == "2020-01-01"

    @pytest.mark.parametrize("own, stands", [
        ({"event_date": "2024-09-30", "source_date": "2024-11-14"}, 9.9),     # the newest word of that day is its own
        ({"event_date": "2025-02-14", "source_date": "2025-02-14"}, 4.8),     # nobody had said it yet
        ({"event_date": "2024-02-13", "source_date": "2024-02-20"}, 4.8),     # the row's own statement
        ({"event_date": None, "source_date": None}, 4.8),
    ])
    def test_a_statement_newer_than_the_last_row_stands(self, monkeypatch, own, stands):
        # State Street's first list beside the rows of its 13Gs: the first statement of a kind has no row
        from app.profile import _attach_stake_history
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: [row(4.8, None, "2024-02-13")])
        owners = [{"owner": {"id": "br"}, "relationship": {"stake_percent": 9.9, "source_id": "sec", **own}}]
        _attach_stake_history("ms", owners, [], "2024-12-31")
        rel = owners[0]["relationship"]
        assert rel["stake_percent"] == stands and rel["stake_history"] and ("stake_as_of" in rel) == (stands == 4.8)

    def test_in_the_present_the_rows_are_only_marked(self, monkeypatch):
        from app.profile import _attach_stake_history
        monkeypatch.setattr("app.stake_history.history_for_entity",
                            lambda eid: [row(4.8, None, "2024-02-13"), row(7.3, 4.8, "2025-02-13")])
        owners = [{"owner": {"id": "br"}, "relationship": {"stake_percent": 6.1, "source_id": "sec"}},
                  {"owner": {"id": "vg"}, "relationship": {"stake_percent": 8.0, "source_id": "sec"}}]
        _attach_stake_history("ms", owners, [], None)
        assert owners[0]["relationship"] == {"stake_percent": 6.1, "source_id": "sec", "stake_history": True}
        assert owners[1]["relationship"] == {"stake_percent": 8.0, "source_id": "sec"}

    def test_the_mark_is_per_pair_whatever_the_source(self, monkeypatch):
        # another source's series still means "there is history behind this row"
        from app.profile import _attach_stake_history
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: [row(4.8, None, "2024-02-13", src="13f")])
        owners = [{"owner": {"id": "br"}, "relationship": {"stake_percent": 7.3, "source_id": "sec"}}]
        _attach_stake_history("ms", owners, [], "2024-12-31")
        assert owners[0]["relationship"] == {"stake_percent": 7.3, "source_id": "sec", "stake_history": True}

    def test_an_unreadable_table_leaves_the_profile_standing(self, monkeypatch):
        from app.profile import _attach_stake_history
        def boom(eid):
            raise RuntimeError("no such type")
        monkeypatch.setattr("app.stake_history.history_for_entity", boom)
        owners = [{"owner": {"id": "br"}, "relationship": {"stake_percent": 7.3, "source_id": "sec"}}]
        _attach_stake_history("ms", owners, [], "2024-12-31")
        assert owners[0]["relationship"] == {"stake_percent": 7.3, "source_id": "sec"}

    def test_another_sources_history_does_not_touch_the_stake(self, monkeypatch):
        from app.profile import _attach_stake_history
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: [row(4.8, None, "2024-02-13", src="13f")])
        owners = [{"owner": {"id": "br"}, "relationship": {"stake_percent": 7.3, "source_id": "sec"}}]
        _attach_stake_history("ms", owners, [], "2024-12-31")
        assert "stake_as_of" not in owners[0]["relationship"] and owners[0]["relationship"]["stake_percent"] == 7.3

    def test_no_history_means_no_work(self, monkeypatch):
        from app.profile import _attach_stake_history
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: [])
        owners = [{"owner": {"id": "br"}, "relationship": {"stake_percent": 7.3, "source_id": "sec"}}]
        _attach_stake_history("ms", owners, [], "2024-12-31")
        assert owners[0]["relationship"] == {"stake_percent": 7.3, "source_id": "sec"}


# ── One statement per run ────────────────────────────────────────────────────

class TestOneStatementPerRun:
    """A runner that writes the same claim twice in one run (the SEC company
    scrape: a holder's Form 4, then its amendment) states the LAST value
    against the pre-run claim — never a flap through the first. Since
    2026-10-26 a 13D/G and a Form 4 are two claims (keyed by filing family),
    so the one-family flap is what remains to guard."""

    @staticmethod
    def _write(stake, **kw):
        from app.claims import KIND_OWNS, record_claim
        record_claim(kind=KIND_OWNS, from_id="em", to_id="tsla", source_id="sec",
                     stake_percent=stake, **kw)

    @staticmethod
    def _creates(calls):
        return [(p["sh_stake_percent__0"], p["sh_previous_percent__0"], p["sh_filing_type__0"])
                for s, p in calls if s.startswith("CREATE VERTEX StakeHistory")]

    def _stored(self, stake=28.4419):
        from app.claims import owns_claim_key
        key = owns_claim_key("em", "tsla", "sec", "Form 4")        # the insider family's claim
        return claim(stake, claim_key=key, from_id="em", to_id="tsla", filing_type="Form 4",
                     source_date="2026-06-17", denominator_date="2026-07-16")

    def test_the_last_write_is_the_statement_and_the_flap_is_never_recorded(self):
        from app.stake_history import one_statement_per_run
        fake, calls = sql_recorder(stored=self._stored())
        with patch("app.db.arcadedb.run_sql", fake):
            with one_statement_per_run():
                self._write(19.9, filing_type="Form 4", event_date="2026-06-16")
                self._write(28.4188, filing_type="Form 4", source_date="2026-06-17",
                            denominator_date="2026-10-15")
                assert not any(s.startswith("CREATE") for s, _ in calls)   # nothing until the end
        verbs = [s.split()[0] + (" claim" if "FROM Claim WHERE claim_key IN" in s else
                                 " history" if "StakeHistory" in s else "") for s, _ in calls]
        assert verbs == ["SELECT claim", "UPDATE", "UPDATE", "SELECT history",
                         "CREATE history", "CREATE history"]
        assert self._creates(calls) == [(28.4419, None, "Form 4"), (28.4188, 28.4419, "Form 4")]
        assert not any(p.get("sh_stake_percent__0") == 19.9 for _, p in calls)
        assert [p["sh_as_of__0"] for s, p in calls if s.startswith("CREATE")] == ["2026-07-16", "2026-10-15"]

    def test_a_flap_back_to_the_stored_number_writes_nothing(self):
        from app.stake_history import one_statement_per_run
        fake, calls = sql_recorder(stored=self._stored())
        with patch("app.db.arcadedb.run_sql", fake):
            with one_statement_per_run():
                self._write(19.9, filing_type="Form 4")
                self._write(28.4419, filing_type="Form 4")
        assert [s.split()[0] for s, _ in calls] == ["SELECT", "UPDATE", "UPDATE"]

    def test_the_stored_claim_is_read_once_per_key_at_its_first_write(self):
        from app.claims import KIND_OWNS, record_claim
        from app.stake_history import one_statement_per_run
        fake, calls = sql_recorder(stored=self._stored())
        with patch("app.db.arcadedb.run_sql", fake):
            with one_statement_per_run():
                self._write(19.9, filing_type="13G/A")
                record_claim(kind=KIND_OWNS, from_id="x", to_id="tsla", source_id="sec",
                             stake_percent=6.0, filing_type="13G")
                self._write(27.0, filing_type="Form 4")
                self._write(26.0, filing_type="Form 4")
        pre_reads = [p["keys"] for s, p in calls if "FROM Claim WHERE claim_key IN" in s]
        # three keys: em's 13D/G claim, x's, em's Form 4 claim (read once, the second write reuses it)
        assert len(pre_reads) == 3 and all(len(k) == 1 for k in pre_reads)
        assert self._creates(calls) == [(28.4419, None, "Form 4"), (26.0, 28.4419, "Form 4")]

    def test_outside_the_block_history_is_immediate_again(self):
        from app.stake_history import one_statement_per_run
        fake, calls = sql_recorder(stored=self._stored())
        with patch("app.db.arcadedb.run_sql", fake):
            with one_statement_per_run():
                pass
            self._write(19.9, filing_type="Form 4")
        assert [s.split()[0] for s, _ in calls] == ["SELECT", "SELECT", "UPDATE", "CREATE", "CREATE"]

    def test_a_failed_pre_read_skips_that_key_only_and_raises_nothing(self):
        from app.claims import KIND_OWNS, record_claim
        from app.stake_history import one_statement_per_run
        inner, calls = sql_recorder(stored=self._stored())

        def fake(sql, params=None, **kw):
            if "FROM Claim WHERE claim_key IN" in sql and self._stored()["claim_key"] not in params["keys"]:
                raise RuntimeError("db away")
            return inner(sql, params, **kw)
        with patch("app.db.arcadedb.run_sql", fake):
            with one_statement_per_run():
                record_claim(kind=KIND_OWNS, from_id="x", to_id="tsla", source_id="sec",
                             stake_percent=6.0, filing_type="13G")
                self._write(27.0, filing_type="Form 4")
        assert self._creates(calls) == [(28.4419, None, "Form 4"), (27.0, 28.4419, "Form 4")]

    def test_an_exception_in_the_run_still_writes_the_rows_of_what_landed(self):
        from app.stake_history import one_statement_per_run
        fake, calls = sql_recorder(stored=self._stored())
        with patch("app.db.arcadedb.run_sql", fake):
            with pytest.raises(RuntimeError, match="later"):
                with one_statement_per_run():
                    self._write(27.0, filing_type="Form 4")
                    raise RuntimeError("later")
        assert self._creates(calls) == [(28.4419, None, "Form 4"), (27.0, 28.4419, "Form 4")]

    def test_nested_blocks_join_the_outer_run(self):
        from app.stake_history import one_statement_per_run
        fake, calls = sql_recorder(stored=self._stored())
        with patch("app.db.arcadedb.run_sql", fake):
            with one_statement_per_run():
                with one_statement_per_run():
                    self._write(19.9, filing_type="13G/A")
                assert not any(s.startswith("CREATE") for s, _ in calls)
                self._write(28.4419, filing_type="Form 4")
        assert not any(s.startswith("CREATE") for s, _ in calls)

    def test_usable_as_a_decorator(self):
        from app.stake_history import one_statement_per_run

        @one_statement_per_run()
        def scrape():
            self._write(19.9, filing_type="13G/A")
            self._write(28.4188, filing_type="Form 4")
        fake, calls = sql_recorder(stored=self._stored())
        with patch("app.db.arcadedb.run_sql", fake):
            scrape()
        assert self._creates(calls) == [(28.4419, None, "Form 4"), (28.4188, 28.4419, "Form 4")]

    def test_a_role_claim_inside_the_run_is_written_and_ignored(self):
        from app.claims import KIND_ROLE, record_claim
        from app.stake_history import one_statement_per_run
        fake, calls = sql_recorder()
        with patch("app.db.arcadedb.run_sql", fake):
            with one_statement_per_run():
                record_claim(kind=KIND_ROLE, from_id="p", to_id="tsla", source_id="sec", role="CEO")
        assert [s.split()[0] for s, _ in calls] == ["UPDATE"]


class TestStatementDatedBeforeTheOneItReplaces:
    """Musk → Tesla: the Form 4 claim (28.4 % of record, restated against the
    10-Q total of 2026-10-15) is replaced by his 13G/A statement (19.9 %, as of
    2026-06-16). The replaced statement is dated AFTER the new one, so it is not
    kept as a prior row — time travel would show it after the 13G/A's day."""

    OLD = dict(stake=28.4188, filing_type="Form 4", event_date=None, source_date="2026-06-17",
               denominator_date="2026-10-15")
    NEW = dict(stake=19.9, filing_type="13G/A", event_date="2026-06-16", source_date="2026-06-17",
               denominator_date=None)

    def test_no_replaced_row_but_the_previous_number_is_kept(self):
        rows = rows_for(claim(**self.OLD), claim(**self.NEW), had_history=False, now=NOW)
        assert [(r["stake_percent"], r["previous_percent"], r["as_of"], r["filing_type"]) for r in rows] == [
            (19.9, 28.4188, "2026-06-16", "13G/A")]
        assert stakes_as_of(rows, "2026-12-31")[("br", "ms", "sec")]["stake_percent"] == 19.9

    def test_a_same_day_replacement_keeps_the_replaced_statement(self):
        old = claim(28.4188, filing_type="Form 4", source_date="2026-06-16", denominator_date=None)
        rows = rows_for(old, claim(**self.NEW), had_history=False, now=NOW)
        assert [(r["stake_percent"], r["as_of"]) for r in rows] == [(28.4188, "2026-06-16"), (19.9, "2026-06-16")]

    def test_the_later_statement_still_keeps_the_earlier_one(self):
        rows = rows_for(claim(**self.NEW), claim(**self.OLD), had_history=False, now=NOW)
        assert [(r["stake_percent"], r["as_of"]) for r in rows] == [(19.9, "2026-06-16"), (28.4188, "2026-10-15")]


# ── A recalculated stake (findings item 213) ─────────────────────────────────

ACC = "https://www.sec.gov/Archives/edgar/data/19617/000001961726000358/0000019617-26-000358-index.htm"


def filed(stake=7.3, **kw):
    """JPMorgan's 13G on HubSpot as its filer's side writes it: the filed percent."""
    return claim(stake, event_date="2026-09-30", source_date="2026-10-13", filing_type="13G", source_url=ACC, **kw)


def restated(stake=7.447, total_day="2026-11-16", total=52_000_000.0, said=7.3, **kw):
    """… and as the issuer's side does: the count over the newest total, saying what was filed."""
    return filed(stake, denominator_date=total_day, shares_outstanding=total, share_class="Common Stock",
                 filed_stake_percent=said, **kw)


def brief(rows):
    return [(r["stake_percent"], r["previous_percent"], r["as_of"], r["restated"]) for r in rows]


PAIR = [(7.3, None, "2026-09-30", False), (7.447, 7.3, "2026-11-16", True)]


class TestARecalculatedStake:
    def test_the_issuers_side_first_writes_the_filed_and_the_recalculated_number(self):
        # rebuild 2026-12-04b: HubSpot's scrape wrote first and the claim's first
        # statement was the recalculated one — no row, where 12-04 had the pair
        rows = rows_for(None, restated(), had_history=False, now=NOW)
        assert brief(rows) == PAIR
        assert (rows[1]["shares_outstanding"], rows[1]["share_class"]) == (52_000_000.0, "Common Stock")
        assert (rows[0]["shares_outstanding"], rows[0]["share_class"]) == (None, "Common Stock")

    def test_the_filers_side_first_writes_the_same_two(self):
        assert brief(rows_for(filed(), restated(), had_history=False, now=NOW)) == PAIR

    def test_the_statement_stored_as_recalculated_writes_nothing_again(self):
        assert rows_for(restated(), restated(), had_history=True, now=NOW) == []
        # … nor when its filer's side states the kept figure (item 208)
        assert rows_for(restated(), filed(7.447, denominator_date="2026-11-16"), had_history=True, now=NOW) == []

    def test_a_newer_total_is_one_more_recalculated_row(self):
        rows = rows_for(restated(), restated(7.40, total_day="2026-12-04", total=52_300_000.0), had_history=True, now=NOW)
        assert brief(rows) == [(7.40, 7.447, "2026-12-04", True)]
        assert rows[0]["shares_outstanding"] == 52_300_000.0

    def test_a_new_statement_that_arrives_recalculated_follows_the_one_before(self):
        before = claim(6.0, source_date="2026-02-10", source_url=ACC.replace("000358", "000101"))
        assert brief(rows_for(before, restated(), had_history=False, now=NOW)) == \
            [(6.0, None, "2026-02-10", False), (7.3, 6.0, "2026-09-30", False), (7.447, 7.3, "2026-11-16", True)]
        assert brief(rows_for(before, restated(), had_history=True, now=NOW)) == \
            [(7.3, 6.0, "2026-09-30", False), (7.447, 7.3, "2026-11-16", True)]

    def test_under_the_line_on_both_sides_nothing_is_kept(self):
        assert rows_for(None, restated(3.1, said=3.0), had_history=False, now=NOW) == []

    def test_what_was_filed_counts_only_for_a_recalculated_13dg(self):
        # no newer total: the number IS the filed one
        assert rows_for(None, filed(filed_stake_percent=7.0), had_history=False, now=NOW) == []
        # a Form 4's total is its own (the 15-month denominator), not a recalculation
        form4 = claim(6.0, filing_type="Form 4", source_date="2026-05-01", denominator_date="2026-06-30",
                      filed_stake_percent=5.0)
        assert rows_for(None, form4, had_history=False, now=NOW) == []
        rows = rows_for(claim(7.0, filing_type="Form 4"), form4, had_history=True, now=NOW)
        assert [r["restated"] for r in rows] == [False]

    def test_a_groups_figure_is_no_stake(self):
        # it says what was filed beside its bloc's percentage (findings item 391) and states no stake: no series
        assert rows_for(None, restated(None, said=35.9, bloc_percent=27.58), had_history=False, now=NOW) == []
        assert rows_for(restated(None, said=35.9), restated(None, said=34.0), had_history=False, now=NOW) == []

    def test_a_new_claim_asks_for_history_only_when_it_arrives_recalculated(self):
        fake, calls = sql_recorder()
        with patch("app.db.arcadedb.run_sql", fake):
            assert rows_for_batch([filed()]) == []
        assert not any("StakeHistory" in c[0] for c in calls)
        fake, calls = sql_recorder()
        with patch("app.db.arcadedb.run_sql", fake):
            assert brief(rows_for_batch([restated()])) == PAIR
        assert sum("count(*) AS n FROM StakeHistory" in c[0] for c in calls) == 1

    def test_the_claim_does_not_store_what_was_filed(self):
        from app.claims import KIND_OWNS, record_claim
        fake, calls = sql_recorder()
        with patch("app.db.arcadedb.run_sql", fake):
            record_claim(kind=KIND_OWNS, from_id="br", to_id="ms", source_id="sec", stake_percent=7.447,
                         event_date="2026-09-30", source_date="2026-10-13", filing_type="13G", source_url=ACC,
                         denominator_date="2026-11-16", shares_outstanding=52_000_000, share_class="Common Stock",
                         filed_stake_percent=7.3)
        update = next(c for c in calls if c[0].startswith("UPDATE Claim"))
        assert "filed_stake_percent" not in update[0] and "filed_stake_percent" not in update[1]
        creates = [c[1] for c in calls if c[0].startswith("CREATE VERTEX StakeHistory")]
        assert [(p["sh_stake_percent__0"], p["sh_restated__0"]) for p in creates] == [(7.3, False), (7.447, True)]

    def test_inside_a_run_the_pair_is_written_at_its_end(self):
        from app.claims import KIND_OWNS, record_claim
        from app.stake_history import one_statement_per_run
        fake, calls = sql_recorder()
        with patch("app.db.arcadedb.run_sql", fake):
            with one_statement_per_run():
                record_claim(kind=KIND_OWNS, from_id="br", to_id="ms", source_id="sec", stake_percent=7.447,
                             event_date="2026-09-30", source_date="2026-10-13", filing_type="13G", source_url=ACC,
                             denominator_date="2026-11-16", shares_outstanding=52_000_000, filed_stake_percent=7.3)
        creates = [c[1] for c in calls if c[0].startswith("CREATE VERTEX StakeHistory")]
        assert [(p["sh_stake_percent__0"], p["sh_restated__0"]) for p in creates] == [(7.3, False), (7.447, True)]


def rrow(stake, previous, as_of, total=None, cls=None, **kw):
    return {**row(stake, previous, as_of, **kw), "restated": total is not None, "shares_outstanding": total,
            "share_class": cls}


class TestARecalculationIsNoCrossing:
    def test_a_recalculated_row_crosses_nothing(self):
        # State Street → United States Antimony: 5.5 % filed, 3.93 % after a share issue
        assert crossings([rrow(5.5, None, "2026-09-30"), rrow(3.93, 5.5, "2026-11-16", total=1.4e8)]) == []

    def test_the_next_statement_is_measured_from_the_last_one_filed(self):
        series = [rrow(5.5, None, "2026-09-30"), rrow(4.9, 5.5, "2026-11-16", total=1.4e8)]
        # back over the line by the holder's own word: it never said it was under
        assert crossings(series + [rrow(5.2, 4.9, "2027-02-10")]) == []
        out = crossings(series + [rrow(4.0, 4.9, "2027-02-10")])
        assert [(c["crossing"], c["previous_percent"], c["stake_percent"]) for c in out] == [("dropped", 5.5, 4.0)]

    def test_each_holders_series_is_its_own(self):
        out = crossings([rrow(4.0, None, "2026-01-01"), rrow(9.0, None, "2026-01-02", frm="other"),
                         rrow(6.0, 4.0, "2026-06-01")])
        assert [(c["from_id"], c["crossing"]) for c in out] == [("br", "reached")]


class TestShareTotals:
    def test_one_entry_per_day_and_class_however_many_holders(self):
        from app.stake_history import share_totals
        rows = [rrow(7.3, None, "2026-09-30"), rrow(7.447, 7.3, "2026-11-16", total=5.2e7, cls="Common Stock"),
                rrow(6.1, 6.0, "2026-11-16", total=5.2e7, cls="Common Stock", frm="other"),
                rrow(40.0, 41.0, "2026-11-16", total=9.0e6, cls="Class B", frm="founder"),
                # what this company holds of another is that company's total
                rrow(8.0, 8.1, "2026-10-01", total=1.0e8, frm="ms", to="li")]
        quiet = {"rise_percent": None, "statements_from": None}
        assert share_totals(rows, "ms") == [
            {"as_of": "2026-11-16", "share_class": "Class B", "shares_outstanding": 9.0e6, "source_id": "sec", "holders": 1,
             **quiet},
            {"as_of": "2026-11-16", "share_class": "Common Stock", "shares_outstanding": 5.2e7, "source_id": "sec",
             "holders": 2, **quiet}]

    def test_a_total_far_above_the_statements_says_so(self):
        # findings item 257 — Skyworks after Qorvo: 150,472,782 shares → 234,854,620
        from app.stake_history import share_totals
        rows = [rrow(7.0, None, "2026-09-30"), rrow(4.485, 7.0, "2026-10-30", total=2.3485e8, cls="Common Stock"),
                rrow(9.9, None, "2026-06-30", frm="b"), rrow(6.343, 9.9, "2026-10-30", total=2.3485e8, cls="Common Stock", frm="b"),
                # a holder the total hardly moved is not what the rise is measured from, however old its statement
                rrow(5.2, None, "2026-05-01", frm="c"), rrow(5.1, 5.2, "2026-10-30", total=2.3485e8, cls="Common Stock", frm="c")]
        (total,) = share_totals(rows, "ms")
        assert total["rise_percent"] == 56.1 and total["statements_from"] == "2026-06-30" and total["holders"] == 3

    def test_the_rise_is_measured_from_what_the_holder_filed_not_from_an_earlier_recalculation(self):
        from app.stake_history import share_totals
        rows = [rrow(8.0, None, "2026-03-31"), rrow(7.5, 8.0, "2026-06-30", total=1.07e8, cls="Common Stock"),
                rrow(5.0, 7.5, "2026-10-30", total=1.6e8, cls="Common Stock")]
        by_day = {t["as_of"]: t for t in share_totals(rows, "ms")}
        assert by_day["2026-06-30"]["rise_percent"] is None                      # + 7 %
        assert by_day["2026-10-30"]["rise_percent"] == 60.0                      # 8.0 filed, 5.0 now — not 7.5 → 5.0
        assert by_day["2026-10-30"]["statements_from"] == "2026-03-31"

    def test_a_rise_inside_the_filed_percents_rounding_is_none(self):
        # findings item 317 — ThredUp: "0.1 %" filed, 0.0718 % of a total 3 % higher; a second holder says the 3 %
        from app.stake_history import share_totals
        rows = [rrow(0.1, None, "2026-02-13"), rrow(0.0718, 0.1, "2026-03-31", total=1.29e8, cls="Common Stock"),
                rrow(8.12, None, "2026-02-10", frm="b"), rrow(7.88, 8.12, "2026-03-31", total=1.29e8, cls="Common Stock", frm="b")]
        (total,) = share_totals(rows, "ms")
        assert (total["rise_percent"], total["statements_from"], total["holders"]) == (None, None, 2)

    def test_the_statements_a_rise_is_measured_from_leave_the_vague_holder_out(self):
        from app.stake_history import share_totals
        rows = [rrow(0.1, None, "2026-01-05"), rrow(0.06, 0.1, "2026-10-30", total=2.3e8, cls="Common Stock"),
                rrow(7.0, None, "2026-09-30", frm="b"), rrow(4.485, 7.0, "2026-10-30", total=2.3e8, cls="Common Stock", frm="b")]
        (total,) = share_totals(rows, "ms")
        assert (total["rise_percent"], total["statements_from"]) == (56.1, "2026-09-30")       # not + 66.7 % since January

    def test_a_row_whose_statement_is_not_in_the_series_is_measured_from_its_previous_number(self):
        from app.stake_history import share_totals
        (total,) = share_totals([rrow(4.0, 6.0, "2026-10-30", total=1.5e8, cls="Common Stock")], "ms")
        assert total["rise_percent"] == 50.0 and total["statements_from"] is None

    def test_one_class_in_several_wordings_is_one_entry(self):
        # findings item 216: HubSpot's total stood twice, once per cover's wording
        from app.stake_history import share_totals
        rows = [rrow(7.4, 7.3, "2026-11-16", total=5.2e7, cls="Common Stock, par value $0.001 per share"),
                rrow(6.1, 6.0, "2026-11-16", total=5.2e7, cls="COMMON STOCK", frm="b"),
                rrow(5.1, 5.0, "2026-11-16", total=5.2e7, cls="Common Stock", frm="c"),
                rrow(5.6, 5.5, "2026-11-16", total=5.2e7, cls="Common Stock", frm="d"),
                # another class stays its own entry, and so does the class on another day
                rrow(40.0, 41.0, "2026-11-16", total=9.0e6, cls="Class B Common Stock", frm="founder"),
                rrow(7.5, 7.4, "2026-12-01", total=5.3e7, cls="common stock")]
        assert [(t["as_of"], t["share_class"], t["shares_outstanding"], t["holders"]) for t in share_totals(rows, "ms")] == [
            ("2026-11-16", "Class B Common Stock", 9.0e6, 1),
            ("2026-11-16", "Common Stock", 5.2e7, 4),
            ("2026-12-01", "common stock", 5.3e7, 1)]

    def test_among_equally_used_wordings_the_shortest_is_shown(self):
        from app.stake_history import share_totals
        rows = [rrow(7.4, 7.3, "2026-11-16", total=5.2e7, cls="Common Stock, par value $0.001 per share"),
                rrow(6.1, 6.0, "2026-11-16", total=5.2e7, cls="Common Stock", frm="b")]
        assert [t["share_class"] for t in share_totals(rows, "ms")] == ["Common Stock"]
        assert [t["share_class"] for t in share_totals(list(reversed(rows)), "ms")] == ["Common Stock"]

    def test_the_timeline_tells_the_total_once_and_no_holders_percent(self, client, fake_db, monkeypatch):
        fake_db.queue([], [], [])
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: [
            rrow(5.5, None, "2026-09-30"), rrow(3.93, 5.5, "2026-11-16", total=1.4e8, cls="Common Stock"),
            rrow(6.0, None, "2026-09-30", frm="other"), rrow(4.3, 6.0, "2026-11-16", total=1.4e8, cls="Common Stock", frm="other")])
        monkeypatch.setattr("app.timeline._reported_deals", lambda eid: [])
        events = client.get("/v1/relationships/history/ms").json()
        assert not [e for e in events if e["kind"].startswith("stake_")]
        totals = [e for e in events if e["kind"] == "share_total"]
        assert [(e["since"], e["shares_outstanding"], e["share_class"], e["holders"], e["party"]) for e in totals] == \
            [("2026-11-16", 1.4e8, "Common Stock", 2, None)]
        # + 40 %: the size is said; no deal is stored for this company
        assert (totals[0]["rise_percent"], totals[0]["statements_from"], totals[0]["deals"]) == (39.9, "2026-09-30", [])

    def test_the_timeline_names_the_deals_completed_between_the_statements_and_the_total(self, client, fake_db, monkeypatch):
        fake_db.queue([], [], [])
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: [
            rrow(7.0, None, "2026-09-30"), rrow(4.485, 7.0, "2026-10-30", total=2.3485e8, cls="Common Stock")])
        monkeypatch.setattr("app.timeline._reported_deals", lambda eid: [
            "2026-10-05|share_merger|0001604778|Qorvo, Inc.|https://www.sec.gov/x-index.htm",
            "2025-02-01|completion|||https://www.sec.gov/old-index.htm"])            # before the statements
        (total,) = [e for e in client.get("/v1/relationships/history/ms").json() if e["kind"] == "share_total"]
        assert total["rise_percent"] == 56.1
        assert total["deals"] == [{"day": "2026-10-05", "kind": "share_merger", "other_cik": "0001604778",
                                   "other_name": "Qorvo, Inc.", "source_url": "https://www.sec.gov/x-index.htm"}]

    def test_a_total_that_hardly_moved_asks_for_no_deals(self, client, fake_db, monkeypatch):
        fake_db.queue([], [], [])
        monkeypatch.setattr("app.stake_history.history_for_entity", lambda eid: [
            rrow(7.3, None, "2026-09-30"), rrow(7.1, 7.3, "2026-11-16", total=5.2e7, cls="Common Stock")])
        monkeypatch.setattr("app.timeline._reported_deals",
                            lambda eid: pytest.fail("no rise, nothing to read"))
        (total,) = [e for e in client.get("/v1/relationships/history/ms").json() if e["kind"] == "share_total"]
        assert (total["rise_percent"], total["deals"]) == (None, [])


# ── A holding that has ended (findings item 480) ──────────

class TestTheFigureOfAHoldingThatHasEnded:
    END = "2025-03-31"

    @staticmethod
    def holding(**over):
        # 16.2 % of 128,000,000 shares as filed; there are 205,100,000 since a merger
        return {"stake_percent": 10.11, "filed_stake_percent": 16.2, "shares": 20_736_000.0, "shares_outstanding": 205_100_000.0,
                "denominator_date": "2026-11-02", "ownership_type": "minority", **over}

    def test_it_is_the_percentage_filed(self):
        assert figure_at_end(self.holding(), self.END) == {
            "stake_percent": 16.2, "filed_stake_percent": None, "denominator_date": None,
            "shares_outstanding": 128_000_000, "ownership_type": "minority"}

    def test_its_kind_goes_by_that_percentage(self):
        found = figure_at_end(self.holding(stake_percent=18.9, filed_stake_percent=20.4), self.END)
        assert (found["stake_percent"], found["ownership_type"]) == (20.4, "controlling")

    @pytest.mark.parametrize("total", ["2025-03-31", "2024-02-13"])
    def test_a_total_of_that_day_or_before_stands(self, total):
        assert figure_at_end(self.holding(denominator_date=total), self.END) == {}

    @pytest.mark.parametrize("as_filed", [dict(filed_stake_percent=None, denominator_date=None),
                                          dict(filed_stake_percent=None)])
    def test_a_figure_nobody_recalculated_stands(self, as_filed):
        assert figure_at_end(self.holding(**as_filed), self.END) == {}

    def test_the_newest_total_of_before_the_end_does(self):
        def was(day, pct, total):
            return {"denominator_date": day, "stake_percent": pct, "shares_outstanding": total}
        earlier = [was("2024-05-06", 16.0, 129_600_000.0), was("2025-02-10", 15.9, 130_400_000.0), was("2025-08-04", 15.7, 132_000_000.0),
                   was(None, 16.2, 128_000_000.0), {**was("2025-03-01", None, 131_000_000.0), "bloc_percent": 15.8}]
        assert figure_at_end(self.holding(), self.END, earlier) == {
            "stake_percent": 15.9, "filed_stake_percent": 16.2, "denominator_date": "2025-02-10",
            "shares_outstanding": 130_400_000.0, "ownership_type": "minority"}

    def test_a_filing_groups_figure_is_its_blocs(self):
        group = self.holding(stake_percent=None, bloc_percent=27.5, filed_stake_percent=35.7, shares=None, voting_shares=35_700_000.0,
                             ownership_type="controlling")
        assert figure_at_end(group, self.END) == {
            "bloc_percent": 35.7, "filed_stake_percent": None, "denominator_date": None, "shares_outstanding": 100_000_000,
            "ownership_type": "controlling"}
        # … and its kind that of its votes, where the issuer's table states them
        assert "ownership_type" not in figure_at_end({**group, "voting_power_pct": 61.0, "ownership_type": "majority"}, self.END)

    def test_a_filing_groups_figure_on_a_day(self):
        """It has no series, and its line stands in the readings of a past date (findings item 394)."""
        group = self.holding(stake_percent=None, bloc_percent=27.5, filed_stake_percent=35.7, shares=35_700_000.0, voting_shares=35_700_000.0,
                             company_percent=20.1, event_date="2025-01-10", source_date="2025-01-14")
        # by a total of after that day it is the percentage filed, as of the statement
        found = figure_on(group, self.END)
        assert (found["bloc_percent"], found["filed_stake_percent"], found["stake_as_of"]) == (35.7, None, "2025-01-10")
        # … by one of before, what the edge says, as of that total
        assert figure_on(group, "2026-12-01") == {"stake_as_of": "2026-11-02"}
        # nothing is known of a day before its newest statement, and a later share of the company is none of then
        for dated in (group, {**group, "event_date": None}):
            assert set(figure_on(dated, "2025-01-09").values()) == {None}
            assert {"bloc_percent", "voting_shares", "shares", "company_percent"} <= figure_on(dated, "2025-01-09").keys()
        assert figure_on({**group, "event_date": None}, "2025-01-12")["bloc_percent"] is None        # filed two days later

    def test_the_shares_held_are_a_part_of_the_class_by_the_same_total(self):
        # 18,745,855 filed as 39.9 %, 16,852,372 of them held: 37.38 % of a class of 45,088,610
        split = self.holding(stake_percent=33.7915, filed_stake_percent=39.9, shares=18_745_855.0, shares_outstanding=55_475_361.0,
                             held_shares=16_852_372.0, held_percent=31.4516)
        found = figure_at_end(split, self.END)
        assert (found["stake_percent"], found["held_percent"]) == (39.9, 37.3761)
        # behind a cap the percentage stays as filed, and nothing says of which day the held part is
        capped = {**split, "stake_percent": 39.9, "filed_stake_percent": None, "denominator_date": None}
        assert figure_at_end(capped, self.END) == {"held_percent": 37.3761}
        assert figure_at_end({**capped, "held_percent": 37.3761}, self.END) == {}


def _url(n):
    return f"https://www.sec.gov/Archives/edgar/data/10/{n:018d}/{n // 10**8:010d}-{n // 10**6 % 100:02d}-{n % 10**6:06d}-index.htm"


class TestWhichRowsGo:
    """`_strike`: the rows that say nothing of the holding any more, and the
    statement's own when it is the last one: the claim holds it."""
    OWN, OTHER, NONE = {"source_url": _url(20_24_000007)}, {"source_url": _url(20_26_000009)}, {"source_url": None}

    @pytest.mark.parametrize("left, statement, deleted", [
        ([OWN], OWN, ["#1:0", "#1:1"]),
        ([OTHER], OWN, ["#1:1"]),
        ([OWN, OTHER], OWN, ["#1:2"]),              # others stand beside it
        ([], OWN, ["#1:0"]),
        ([OWN], None, ["#1:1"]),                    # a total's row is written: nothing stands as filed
        ([NONE], NONE, ["#1:1"]),                   # without an address nothing says they are one
    ])
    def test_beside_the_one_that_goes(self, left, statement, deleted):
        series = [{**r, "rid": f"#1:{n}"} for n, r in enumerate([*left, self.OTHER])]
        assert self._strike(series, series[-1:], statement) == deleted

    def test_where_none_goes_the_last_one_stays(self):
        assert self._strike([{**self.OWN, "rid": "#1:0"}], [], self.OWN) == []

    @staticmethod
    def _strike(series, gone, statement):
        with patch("app.db.arcadedb.run_sql") as sql:
            stake_history._strike(series, gone, statement)
        assert all(c.args[0].startswith("DELETE FROM ") for c in sql.call_args_list)
        return sorted(c.args[0].removeprefix("DELETE FROM ") for c in sql.call_args_list)


@pytest.mark.parametrize("held", [[], [{"from_id": "a", "to_id": "b", "source_id": "gleif", "source_url": None, "stake_percent": 100.0}]])
def test_a_holding_that_cites_no_filing_has_nothing_to_settle(held):
    with patch("app.db.arcadedb.run_sql", return_value=held) as sql:
        assert stake_history.settle_ended("#1:0", "2025-03-31") == {}
    assert sql.call_count == 1                          # the edge alone was looked at
