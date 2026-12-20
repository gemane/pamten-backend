"""The deals a company reported as completed (`app/share_deals.py`, findings
items 257 and 309). Skyworks + Qorvo: 150,472,782 shares → 234,854,620."""
import pytest

from app import share_deals as sd

QORVO = "2026-10-05|share_merger|0001604778|Qorvo, Inc.|https://www.sec.gov/x-index.htm"
PLAIN = "2025-10-21|completion|||https://www.sec.gov/y-index.htm"


class TestTheStoredEntry:
    def test_a_merger_round_trips(self):
        assert sd.entry("2026-10-05", sd.SHARE_MERGER, "0001604778", "Qorvo, Inc.", "https://www.sec.gov/x-index.htm") == QORVO
        assert sd.parse(QORVO) == {"day": "2026-10-05", "kind": "share_merger", "other_cik": "0001604778",
                                   "other_name": "Qorvo, Inc.", "source_url": "https://www.sec.gov/x-index.htm"}

    def test_a_completion_names_nobody(self):
        assert sd.entry("2025-10-21", sd.COMPLETION, None, None, "https://www.sec.gov/y-index.htm") == PLAIN
        assert sd.parse(PLAIN)["other_name"] is None and sd.parse(PLAIN)["other_cik"] is None

    def test_a_separator_in_a_name_does_not_break_the_entry(self):
        made = sd.entry("2026-01-01", sd.SHARE_MERGER, "1", "A | B  Corp", "u")
        assert sd.parse(made)["other_name"] == "A B Corp"

    @pytest.mark.parametrize("day, kind", [(None, "share_merger"), ("2026-13", "share_merger"), ("2026-10-05", "bought")])
    def test_no_entry_without_a_day_or_for_an_unknown_kind(self, day, kind):
        assert sd.entry(day, kind, None, None, None) is None

    @pytest.mark.parametrize("value", ["", "2026-10-05|share_merger|x", "2026-10-05|bought|||", "soon|completion|||"])
    def test_a_malformed_entry_is_nothing(self, value):
        assert sd.parse(value) is None


class TestBetween:
    def test_after_the_statements_and_up_to_the_total(self):
        days = lambda after, until: [d["day"] for d in sd.between([QORVO, PLAIN, "junk"], after, until)]  # noqa: E731
        assert days("2025-09-30", "2026-10-30") == ["2025-10-21", "2026-10-05"]         # oldest first
        assert days("2026-09-30", "2026-10-30") == ["2026-10-05"]
        assert days("2026-10-05", "2026-10-30") == []                                    # the statement's own day is before
        assert days("2026-09-30", "2026-10-05") == ["2026-10-05"]                        # the total's day counts
        assert days("2026-09-30", "2026-10-04") == []

    @pytest.mark.parametrize("after, until", [(None, "2026-10-30"), ("2026-09-30", None)])
    def test_no_window_no_deals(self, after, until):
        assert sd.between([QORVO], after, until) == []


class TestTheRise:
    def test_filed_over_recalculated_is_new_over_old(self):
        # 7.0 % of 150,472,782 is 4.48 % of 234,854,620: + 56 %
        assert sd.rise_percent([(7.0, 4.485)]) == pytest.approx(56.1, abs=0.1)

    def test_the_largest_among_the_holders(self):
        # MasterBrand: two holders filed before the merger, five after it — a median says nothing happened
        assert sd.rise_percent([(10.0, 6.25), (10.0, 6.29), (5.0, 5.0), (6.0, 6.0), (7.0, 7.0), (8.0, 8.0), (9.0, 9.0)]) == 60.0

    @pytest.mark.parametrize("pairs", [[(5.44, 5.0)],            # + 8.8 %
                                       [(5.0, 5.5)],             # a buy-back
                                       [], [(None, 4.0)], [(5.0, 0.0)], [(5.0, None)]])
    def test_under_a_tenth_nothing_is_said(self, pairs):
        assert sd.rise_percent(pairs) is None

    def test_a_tenth_itself_is_said(self):
        assert sd.rise_percent([(5.505, 5.0)]) == 10.1            # 5.5045 at the least: a tenth

    # ── findings item 317: a rise inside the filed percent's rounding ──

    @pytest.mark.parametrize("percent, half", [(0.1, 0.05), (5.34, 0.005), (12.345, 0.0005), (4.0, 0.5), (7, 0.5),
                                               (0.00001, 0.000005)])
    def test_half_a_unit_of_the_last_digit(self, percent, half):
        assert sd.rounding_half(percent) == pytest.approx(half)

    @pytest.mark.parametrize("pair", [(0.1, 0.0718),             # ThredUp: "+ 39 %", 0.05 would do
                                      (0.3, 0.2491),             # Amplitude: "+ 20 %"
                                      (5.5, 5.0),                # 5.45 is + 9 %
                                      (5.0, 4.4)])               # "5" may be 4.5
    def test_a_rise_the_rounding_explains_is_none(self, pair):
        assert sd.rise_percent([pair]) is None

    def test_what_is_told_is_filed_over_recalculated(self):
        # judged at 5.55 (+ 11 %), told as it is estimated
        assert sd.rise_percent([(5.6, 5.0)]) == 12.0
        # a vague holder beside one that says it: the vague one is not the largest
        assert sd.rise_percent([(0.1, 0.05), (7.04, 6.0)]) == 17.3

    def test_between_a_tenth_and_a_quarter_is_said(self):
        # the user, 2026-12-20: 27 holdings on dev fell under 5 % on such a rise, with nothing said
        assert sd.rise_percent([(5.5, 4.5)]) == 22.2
